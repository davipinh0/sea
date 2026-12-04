import hashlib
import os
import secrets
from datetime import datetime, timezone
from typing import Optional

from flask import g, jsonify, request
from psycopg2.extras import Json
from sqlalchemy import text

from constants import (
    ACTION_TOKEN_ISSUE,
    ACTION_TOKEN_ROTATE,
    ACTION_TOKEN_REVOKE,
    ACTION_TOKEN_DELETE,
)
from middleware.auth_middleware import (
    V150_ENDPOINT_SLUGS,
    require_admin_or_page_permission,
    require_auth,
    validate_pepper_config,
)
from middleware.db import with_db
from routes.admin import admin_bp
from schemas.tokens import CreateTokenRequest, UpdateTokenRequest
from services import token_cache
from services.audit_service import write_audit_log
from services.events_schema_registry import V150_CATALOG
from utils.validation import validate_body

_KNOWN_EVENT_TYPES = {entry[0] for entry in V150_CATALOG}

_RECOMMENDED_DAYS = 75
_OVERDUE_DAYS = 90


_INBOUND_RESOURCE_TO_TABLE = {
    "sales_orders":    "sales_orders",
    "items":           "items",
    "customers":       "customers",
    "vendors":         "vendors",
    "purchase_orders": "purchase_orders",
}


def _validate_override_keys_against_canonical(
    db, inbound_resources: list, override_keys: list
) -> Optional[list]:
    if not override_keys:
        return None
    tables = sorted(
        {_INBOUND_RESOURCE_TO_TABLE[r] for r in inbound_resources
         if r in _INBOUND_RESOURCE_TO_TABLE}
    )
    if not tables:
        return sorted(override_keys)
    rows = db.execute(
        text(
            "SELECT column_name FROM information_schema.columns "
            " WHERE table_schema = 'public' "
            "   AND table_name = ANY(:tables)"
        ),
        {"tables": tables},
    ).fetchall()
    valid_columns = {r[0] for r in rows}
    unknown = sorted(k for k in override_keys if k not in valid_columns)
    return unknown or None


def _hash_for_storage(plaintext: str) -> str:
    pepper_bytes = validate_pepper_config(os.environ.get("SEA_TOKEN_PEPPER"))
    return hashlib.sha256(pepper_bytes + plaintext.encode("utf-8")).hexdigest()


def _rotation_status(rotated_at: datetime) -> str:
    days = (datetime.now(timezone.utc) - rotated_at).days
    if days >= _OVERDUE_DAYS:
        return "overdue"
    if days >= _RECOMMENDED_DAYS:
        return "recommended"
    return "none"


def _row_to_listing(row) -> dict:
    rotated_at = row.rotated_at
    return {
        "token_id": row.token_id,
        "token_name": row.token_name,
        "warehouse_ids": list(row.warehouse_ids) if row.warehouse_ids else [],
        "event_types": list(row.event_types) if row.event_types else [],
        "endpoints": list(row.endpoints) if row.endpoints else [],
        "connector_id": row.connector_id,
        "status": row.status,
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "rotated_at": rotated_at.isoformat() if rotated_at else None,
        "expires_at": row.expires_at.isoformat() if row.expires_at else None,
        "revoked_at": row.revoked_at.isoformat() if row.revoked_at else None,
        "last_used_at": row.last_used_at.isoformat() if row.last_used_at else None,
        "rotation_status": _rotation_status(rotated_at) if rotated_at else "none",
        "source_system": getattr(row, "source_system", None),
        "inbound_resources": (
            list(row.inbound_resources)
            if getattr(row, "inbound_resources", None)
            else []
        ),
        "mapping_override": bool(getattr(row, "mapping_override", False)),
        "mapping_overrides_keys": sorted(
            (getattr(row, "mapping_overrides", None) or {}).keys()
        ),
    }


@admin_bp.route("/scope-catalog", methods=["GET"])
@require_auth
@require_admin_or_page_permission("api-tokens")
@with_db
def scope_catalog():
    from flask import current_app
    from middleware.auth_middleware import (
        V170_INBOUND_RESOURCE_BY_ENDPOINT,
        V190_DOCKD_SLUG,
        _V190_DOCKD_FLASK_ENDPOINTS,
        V1100_POS_SLUG,
        _V1100_POS_FLASK_ENDPOINTS,
    )

    event_types = sorted({entry[0] for entry in V150_CATALOG})
    registered = set(current_app.view_functions.keys())
    endpoints = sorted(
        slug
        for slug, flask_endpoint in V150_ENDPOINT_SLUGS.items()
        if flask_endpoint in registered
    )
    if registered & _V190_DOCKD_FLASK_ENDPOINTS:
        endpoints = sorted(set(endpoints) | {V190_DOCKD_SLUG})
    if registered & _V1100_POS_FLASK_ENDPOINTS:
        endpoints = sorted(set(endpoints) | {V1100_POS_SLUG})
    inbound_resources = sorted(set(V170_INBOUND_RESOURCE_BY_ENDPOINT.values()))
    source_rows = g.db.execute(
        text(
            "SELECT source_system, kind FROM inbound_source_systems_allowlist "
            " ORDER BY source_system"
        )
    ).fetchall()
    source_systems = [
        {"source_system": r.source_system, "kind": r.kind}
        for r in source_rows
    ]
    return jsonify({
        "event_types": event_types,
        "endpoints": endpoints,
        "inbound_resources": inbound_resources,
        "source_systems": source_systems,
    })


@admin_bp.route("/tokens", methods=["POST"])
@require_auth
@require_admin_or_page_permission("api-tokens")
@validate_body(CreateTokenRequest)
@with_db
def create_token(validated):
    if validated.warehouse_ids:
        found_rows = g.db.execute(
            text(
                "SELECT warehouse_id FROM warehouses "
                " WHERE warehouse_id = ANY(:ids)"
            ),
            {"ids": list(validated.warehouse_ids)},
        ).fetchall()
        found = {r.warehouse_id for r in found_rows}
        missing = sorted(set(validated.warehouse_ids) - found)
        if missing:
            return (
                jsonify(
                    {
                        "error": "unknown_warehouse_ids",
                        "missing": missing,
                    }
                ),
                400,
            )
    if validated.event_types:
        unknown = sorted(
            set(validated.event_types) - _KNOWN_EVENT_TYPES
        )
        if unknown:
            return (
                jsonify(
                    {
                        "error": "unknown_event_types",
                        "unknown": unknown,
                        "valid": sorted(_KNOWN_EVENT_TYPES),
                    }
                ),
                400,
            )

    if validated.source_system:
        row = g.db.execute(
            text(
                "SELECT 1 FROM inbound_source_systems_allowlist "
                " WHERE source_system = :ss"
            ),
            {"ss": validated.source_system},
        ).fetchone()
        if row is None:
            return (
                jsonify(
                    {
                        "error": "unknown_source_system",
                        "source_system": validated.source_system,
                    }
                ),
                400,
            )

    override_keys = sorted(validated.mapping_overrides.keys())
    unknown_keys = _validate_override_keys_against_canonical(
        g.db, list(validated.inbound_resources), override_keys
    )
    if unknown_keys:
        return (
            jsonify(
                {
                    "error": "unknown_mapping_overrides_keys",
                    "unknown_keys": unknown_keys,
                    "detail": (
                        "as chaves de mapping_overrides devem ser colunas da(s) tabela(s) canônica(s) dos inbound_resources do token."
                    ),
                }
            ),
            422,
        )

    plaintext = secrets.token_urlsafe(32)
    token_hash = _hash_for_storage(plaintext)

    base_cols = (
        "token_name, token_hash, "
        "warehouse_ids, event_types, endpoints, connector_id, "
        "source_system, inbound_resources, mapping_override, "
        "mapping_overrides"
    )
    base_vals = (
        ":name, :hash, "
        ":wh_ids, :ev_types, :endpoints, :connector_id, "
        ":source_system, :inbound_resources, :mapping_override, "
        ":mapping_overrides"
    )
    base_params = {
        "name": validated.token_name,
        "hash": token_hash,
        "wh_ids": validated.warehouse_ids,
        "ev_types": validated.event_types,
        "endpoints": validated.endpoints,
        "connector_id": validated.connector_id,
        "source_system": validated.source_system,
        "inbound_resources": validated.inbound_resources,
        "mapping_override": validated.mapping_override,
        "mapping_overrides": Json(validated.mapping_overrides),
    }
    if validated.expires_at is not None:
        result = g.db.execute(
            text(
                f"INSERT INTO wms_tokens ({base_cols}, expires_at) "
                f"VALUES ({base_vals}, :expires_at) "
                f"RETURNING token_id, created_at, rotated_at, expires_at, status"
            ),
            {**base_params, "expires_at": validated.expires_at},
        )
    else:
        result = g.db.execute(
            text(
                f"INSERT INTO wms_tokens ({base_cols}) "
                f"VALUES ({base_vals}) "
                f"RETURNING token_id, created_at, rotated_at, expires_at, status"
            ),
            base_params,
        )
    row = result.fetchone()
    write_audit_log(
        g.db,
        action_type=ACTION_TOKEN_ISSUE,
        entity_type="WMS_TOKEN",
        entity_id=row.token_id,
        user_id=g.current_user["username"],
        warehouse_id=None,
        details={
            "token_name": validated.token_name,
            "warehouse_ids": list(validated.warehouse_ids),
            "event_types": list(validated.event_types),
            "endpoints": list(validated.endpoints),
            "connector_id": validated.connector_id,
            "source_system": validated.source_system,
            "inbound_resources": list(validated.inbound_resources),
            "mapping_override": validated.mapping_override,
            "mapping_overrides_keys": override_keys,
            "expires_at": row.expires_at.isoformat() if row.expires_at else None,
        },
    )
    g.db.commit()
    return (
        jsonify(
            {
                "token_id": row.token_id,
                "token_name": validated.token_name,
                "token": plaintext,
                "status": row.status,
                "created_at": row.created_at.isoformat(),
                "rotated_at": row.rotated_at.isoformat(),
                "expires_at": row.expires_at.isoformat() if row.expires_at else None,
            }
        ),
        201,
    )


@admin_bp.route("/tokens", methods=["GET"])
@require_auth
@require_admin_or_page_permission("api-tokens")
@with_db
def list_tokens():
    rows = g.db.execute(
        text(
            """
            SELECT token_id, token_name, warehouse_ids, event_types, endpoints,
                   connector_id, status, created_at, rotated_at, expires_at,
                   revoked_at, last_used_at,
                   source_system, inbound_resources, mapping_override,
                   mapping_overrides
              FROM wms_tokens
             ORDER BY created_at DESC
            """
        )
    ).fetchall()
    return jsonify({"tokens": [_row_to_listing(r) for r in rows]})


@admin_bp.route("/tokens/<int:token_id>/rotate", methods=["POST"])
@require_auth
@require_admin_or_page_permission("api-tokens")
@with_db
def rotate_token(token_id):
    existing = g.db.execute(
        text(
            "SELECT token_id, token_name, status, mapping_overrides "
            "  FROM wms_tokens "
            " WHERE token_id = :tid FOR UPDATE"
        ),
        {"tid": token_id},
    ).fetchone()
    if not existing:
        return jsonify({"error": "Token não encontrado"}), 404
    if existing.status == "revoked":
        return jsonify({"error": "Não é possível rotacionar um token revogado"}), 400

    plaintext = secrets.token_urlsafe(32)
    new_hash = _hash_for_storage(plaintext)
    row = g.db.execute(
        text(
            """
            UPDATE wms_tokens
               SET token_hash = :h,
                   rotated_at = NOW(),
                   status     = 'active'
             WHERE token_id = :tid
             RETURNING rotated_at, expires_at, status
            """
        ),
        {"h": new_hash, "tid": token_id},
    ).fetchone()
    write_audit_log(
        g.db,
        action_type=ACTION_TOKEN_ROTATE,
        entity_type="WMS_TOKEN",
        entity_id=token_id,
        user_id=g.current_user["username"],
        warehouse_id=None,
        details={
            "token_name": existing.token_name,
            "mapping_overrides_keys": sorted(
                (existing.mapping_overrides or {}).keys()
            ),
        },
    )
    g.db.commit()

    token_cache.invalidate(token_id)

    return jsonify(
        {
            "token_id": token_id,
            "token_name": existing.token_name,
            "token": plaintext,
            "status": row.status,
            "rotated_at": row.rotated_at.isoformat(),
            "expires_at": row.expires_at.isoformat() if row.expires_at else None,
        }
    )


@admin_bp.route("/tokens/<int:token_id>/revoke", methods=["POST"])
@require_auth
@require_admin_or_page_permission("api-tokens")
@with_db
def revoke_token(token_id):
    row = g.db.execute(
        text(
            """
            UPDATE wms_tokens
               SET status = 'revoked',
                   revoked_at = NOW()
             WHERE token_id = :tid
             RETURNING token_id, token_name, status, revoked_at
            """
        ),
        {"tid": token_id},
    ).fetchone()
    if not row:
        return jsonify({"error": "Token não encontrado"}), 404
    write_audit_log(
        g.db,
        action_type=ACTION_TOKEN_REVOKE,
        entity_type="WMS_TOKEN",
        entity_id=row.token_id,
        user_id=g.current_user["username"],
        warehouse_id=None,
        details={"token_name": row.token_name},
    )
    g.db.commit()
    token_cache.invalidate(row.token_id)
    return jsonify(
        {
            "token_id": row.token_id,
            "status": row.status,
            "revoked_at": row.revoked_at.isoformat(),
        }
    )


@admin_bp.route("/tokens/<int:token_id>", methods=["DELETE"])
@require_auth
@require_admin_or_page_permission("api-tokens")
@with_db
def delete_token(token_id):
    result = g.db.execute(
        text(
            "DELETE FROM wms_tokens WHERE token_id = :tid "
            "RETURNING token_id, token_name, warehouse_ids, event_types, "
            "endpoints, connector_id, status, "
            "source_system, inbound_resources, mapping_override, "
            "mapping_overrides"
        ),
        {"tid": token_id},
    ).fetchone()
    if not result:
        return jsonify({"error": "Token não encontrado"}), 404
    write_audit_log(
        g.db,
        action_type=ACTION_TOKEN_DELETE,
        entity_type="WMS_TOKEN",
        entity_id=result.token_id,
        user_id=g.current_user["username"],
        warehouse_id=None,
        details={
            "token_name": result.token_name,
            "previous_scope": {
                "warehouse_ids": list(result.warehouse_ids) if result.warehouse_ids else [],
                "event_types": list(result.event_types) if result.event_types else [],
                "endpoints": list(result.endpoints) if result.endpoints else [],
                "connector_id": result.connector_id,
                "status_at_delete": result.status,
                "source_system": result.source_system,
                "inbound_resources": (
                    list(result.inbound_resources)
                    if result.inbound_resources
                    else []
                ),
                "mapping_override": bool(result.mapping_override),
                "mapping_overrides_keys": sorted(
                    (result.mapping_overrides or {}).keys()
                ),
            },
        },
    )
    g.db.commit()
    token_cache.invalidate(result.token_id)
    return ("", 204)
