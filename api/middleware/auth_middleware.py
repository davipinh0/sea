import hashlib
import logging
import os
from datetime import datetime, timezone
from functools import wraps
from typing import Optional
from urllib.parse import unquote

from flask import g, jsonify, make_response, request
from sqlalchemy import text

from constants import AREA_ACCESS_PAGES
from services.auth_service import decode_token
from services.cookie_auth import (
    AUTH_COOKIE_NAME,
    CSRF_PROTECTED_METHODS,
    csrf_token_matches,
)
from services import token_cache
from services import web_sessions

_INVALID_LOGGER = logging.getLogger("sea.auth.wms_token")


FORCED_CHANGE_ALLOWED_ENDPOINTS = frozenset({
    "auth.change_password",
    "auth.logout",
    "auth.me",
})


def _extract_token():
    auth_header = request.headers.get("Authorization")
    if auth_header and auth_header.startswith("Bearer "):
        return auth_header.split(" ", 1)[1], "header"
    cookie_token = request.cookies.get(AUTH_COOKIE_NAME)
    if cookie_token:
        return cookie_token, "cookie"
    return None, None


def require_auth(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        token, source = _extract_token()
        if not token:
            return jsonify({"error": "Unauthorized"}), 401

        if source == "cookie" and request.method in CSRF_PROTECTED_METHODS:
            if not csrf_token_matches():
                return jsonify({"error": "Token CSRF ausente ou inválido"}), 403

        payload = decode_token(token)
        if payload is None:
            return jsonify({"error": "Sessão expirada"}), 401

        import models.database as _db
        db = _db.SessionLocal()
        try:
            row = db.execute(
                text(
                    "SELECT role, is_active, warehouse_ids, password_changed_at, "
                    "must_change_password, allowed_functions "
                    "FROM users WHERE user_id = :uid"
                ),
                {"uid": payload["user_id"]},
            ).fetchone()
            allowed_pages = None
            if row and row.is_active and row.role != "ADMIN":
                page_rows = db.execute(
                    text(
                        "SELECT page_key FROM user_page_permissions "
                        "WHERE user_id = :uid"
                    ),
                    {"uid": payload["user_id"]},
                ).fetchall()
                allowed_pages = [r.page_key for r in page_rows]
            session_problem = (
                web_sessions.check(db, payload.get("jti"), web=source == "cookie", channel=source)
                if row and row.is_active else None
            )
        finally:
            db.close()

        if not row or not row.is_active:
            return jsonify({"error": "Unauthorized"}), 401
        if session_problem == "idle":
            return jsonify({"error": "Sessão encerrada por inatividade"}), 401
        if session_problem == "channel":
            return jsonify({
                "error": "Esta sessão não pode ser usada por este meio. Entre de novo.",
            }), 401
        if session_problem:
            return jsonify({"error": "Sessão encerrada"}), 401

        if row.password_changed_at and payload.get("iat"):
            changed_ts = int(row.password_changed_at.timestamp())
            if payload["iat"] < changed_ts:
                return jsonify({"error": "Sessão invalidada pela troca de senha"}), 401

        payload["role"] = row.role
        payload["warehouse_ids"] = list(row.warehouse_ids) if row.warehouse_ids else []
        payload["allowed_pages"] = allowed_pages
        payload["allowed_functions"] = list(row.allowed_functions or [])

        g.current_user = payload
        g.auth_source = source

        if row.must_change_password and request.endpoint not in FORCED_CHANGE_ALLOWED_ENDPOINTS:
            return jsonify({
                "error": "password_change_required",
                "message": "O administrador precisa alterar a senha antes de acessar outros recursos",
            }), 403

        if payload.get("role") != "ADMIN":
            allowed = payload.get("warehouse_ids") or []

            candidates: list[tuple[str, object]] = []
            if request.view_args and request.view_args.get("warehouse_id") is not None:
                candidates.append(("path", request.view_args["warehouse_id"]))
            query_wid_raw = request.args.get("warehouse_id")
            if query_wid_raw is not None:
                candidates.append(("query", query_wid_raw))
            if request.is_json:
                body = request.get_json(silent=True)
                if body and body.get("warehouse_id") is not None:
                    candidates.append(("body", body["warehouse_id"]))

            req_wid_int: int | None = None
            if candidates:
                try:
                    normalized = {src: int(v) for src, v in candidates}
                except (TypeError, ValueError):
                    return jsonify({"error": "warehouse_id inválido"}), 400
                if len(set(normalized.values())) > 1:
                    return jsonify({
                        "error": "warehouse_id divergente na requisição",
                        "sources": normalized,
                    }), 400
                req_wid_int = next(iter(normalized.values()))

            if req_wid_int is not None and req_wid_int not in allowed:
                return jsonify({"error": "Acesso negado a este armazém"}), 403

        return f(*args, **kwargs)

    return decorated


IDENTITY_HEADER = "X-SEA-Identidade"
IDENTITY_APP = "digital-pin"
AUTH_PROOF_APP = "Digital/PIN no app"
AUTH_PROOF_PHONE = "Liberado no celular (painel web)"


def step_up_denied(purpose):
    if getattr(g, "auth_source", None) != "cookie":
        if request.headers.get(IDENTITY_HEADER) == IDENTITY_APP:
            g.auth_proof = AUTH_PROOF_APP
        return None
    import models.database as _db
    from services import step_up
    db = _db.SessionLocal()
    try:
        released = step_up.use(db, g.current_user.get("jti"), purpose)
        db.commit()
    finally:
        db.close()
    if not released:
        label = step_up.label(purpose)
        return jsonify({
            "error": f"Confirme no app SEA do seu celular para usar {label} no painel.",
            "step_up_required": purpose,
            "user_facing": True,
        }), 403
    g.auth_proof = AUTH_PROOF_PHONE
    return None


def require_step_up(purpose):
    def decorator(f):
        @wraps(f)
        def decorated(*args, **kwargs):
            denied = step_up_denied(purpose)
            if denied is not None:
                return denied
            return f(*args, **kwargs)

        return decorated

    return decorator


CHANGE_PURPOSE = "alteracao"
CHANGE_REASON_HEADER = "X-SEA-Motivo"
CHANGE_REASON_MIN = 10
CHANGE_REASON_MAX = 500
ACTION_CHANGE_JUSTIFIED = "CHANGE_JUSTIFIED"
_CHANGED_ENTITY = (
    ("po_id", "PO"), ("item_id", "ITEM"), ("user_id", "USER"), ("bin_id", "BIN"),
    ("warehouse_id", "WAREHOUSE"),
)


def _log_justified_change(route_kwargs):
    import models.database as _db
    from services.audit_service import write_audit_log

    entity_type, entity_id = "PAINEL", 0
    for key, kind in _CHANGED_ENTITY:
        if isinstance(route_kwargs.get(key), int):
            entity_type, entity_id = kind, route_kwargs[key]
            break
    details = {"rota": f"{request.method} {request.path}"}
    if route_kwargs.get("code"):
        details["codigo"] = str(route_kwargs["code"])[:128]
    db = _db.SessionLocal()
    try:
        write_audit_log(db, ACTION_CHANGE_JUSTIFIED, entity_type, entity_id,
                        g.current_user["username"], None, details)
        db.commit()
    finally:
        db.close()


def require_justified_change(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        if getattr(g, "auth_source", None) == "cookie":
            try:
                reason = unquote(request.headers.get(CHANGE_REASON_HEADER, ""), errors="strict")
            except UnicodeDecodeError:
                reason = ""
            reason = " ".join(reason.split())
            if len(reason) < CHANGE_REASON_MIN:
                return jsonify({
                    "error": "Para salvar, informe o motivo da alteração (pelo menos "
                             f"{CHANGE_REASON_MIN} caracteres) e confirme no app SEA do seu "
                             "celular.",
                    "change_confirmation_required": CHANGE_PURPOSE,
                    "user_facing": True,
                }), 428
            g.change_reason = reason[:CHANGE_REASON_MAX]
        denied = step_up_denied(CHANGE_PURPOSE)
        if denied is not None:
            return denied
        response = make_response(f(*args, **kwargs))
        if g.get("change_reason") and response.status_code < 400:
            _log_justified_change(kwargs)
        return response

    return decorated


def check_warehouse_access(warehouse_id):
    user = g.current_user
    if user.get("role") == "ADMIN":
        return True, None
    allowed = user.get("warehouse_ids") or []
    if warehouse_id is not None and int(warehouse_id) not in allowed:
        return False, (jsonify({"error": "Acesso negado a este armazém"}), 403)
    return True, None


def warehouse_scope_clause(column: str = "warehouse_id") -> tuple[str, dict]:
    user = g.current_user
    if user.get("role") == "ADMIN":
        return "", {}
    allowed = list(user.get("warehouse_ids") or [])
    return f"AND {column} = ANY(:_wscope)", {"_wscope": allowed}


def sees_areas() -> bool:
    pages = g.current_user.get("allowed_pages")
    return pages is None or any(k in pages for k in AREA_ACCESS_PAGES)


def require_role(*roles):
    def decorator(f):
        @wraps(f)
        def decorated(*args, **kwargs):
            if g.current_user["role"] not in roles:
                return jsonify({"error": "Forbidden"}), 403
            return f(*args, **kwargs)

        return decorated

    return decorator


def has_override(override_key: str) -> bool:
    user = g.current_user
    allowed = user.get("allowed_pages")
    if allowed is None:
        return False
    return override_key in allowed


def require_any_page_permission(*page_keys):
    def decorator(f):
        @wraps(f)
        def decorated(*args, **kwargs):
            allowed = g.current_user.get("allowed_pages")
            if allowed is None or any(k in allowed for k in page_keys):
                return f(*args, **kwargs)
            return jsonify({"error": "Permission denied", "page_key": page_keys[0]}), 403

        return decorated

    return decorator


def require_admin_or_page_permission(page_key):
    def decorator(f):
        @wraps(f)
        def decorated(*args, **kwargs):
            user = g.current_user
            allowed = user.get("allowed_pages")
            if allowed is None or page_key in allowed:
                return f(*args, **kwargs)
            return jsonify({
                "error": "Permission denied",
                "page_key": page_key,
            }), 403

        return decorated

    return decorator


_PEPPER_PLACEHOLDER = "replace-me-with-secrets-token-hex-32"
_MIN_PEPPER_CHARS = 32


def validate_pepper_config(raw) -> bytes:
    if raw is None or raw == "":
        raise RuntimeError(
            "SEA_TOKEN_PEPPER environment variable is required for "
            "X-WMS-Token auth. Generate with "
            "python -c 'import secrets; print(secrets.token_hex(32))' "
            "(see .env.example)."
        )
    if not raw.strip():
        raise RuntimeError(
            "SEA_TOKEN_PEPPER is whitespace-only. Generate a real "
            "value with python -c 'import secrets; print(secrets.token_hex(32))'."
        )
    if raw == _PEPPER_PLACEHOLDER or raw.strip() == _PEPPER_PLACEHOLDER:
        raise RuntimeError(
            "SEA_TOKEN_PEPPER is set to the .env.example placeholder "
            "string. Generate a real value with "
            "python -c 'import secrets; print(secrets.token_hex(32))'."
        )
    if len(raw) < _MIN_PEPPER_CHARS:
        raise RuntimeError(
            f"SEA_TOKEN_PEPPER must be at least {_MIN_PEPPER_CHARS} "
            f"characters (got {len(raw)}). Generate with "
            "python -c 'import secrets; print(secrets.token_hex(32))'."
        )
    return raw.encode("utf-8")


def _load_pepper() -> bytes:
    return validate_pepper_config(os.environ.get("SEA_TOKEN_PEPPER"))


def _hash_token(raw: str) -> str:
    return hashlib.sha256(_load_pepper() + raw.encode("utf-8")).hexdigest()


V150_ENDPOINT_SLUGS = {
    "events.poll":       "polling.poll_events",
    "events.ack":        "polling.ack_cursor",
    "events.types":      "polling.list_event_types",
    "events.schema":     "polling.serve_schema",
    "snapshot.inventory": "snapshot.snapshot_inventory",
}

V170_INBOUND_RESOURCE_BY_ENDPOINT = {
    "inbound.post_sales_orders":     "sales_orders",
    "inbound.post_items":            "items",
    "inbound.post_customers":        "customers",
    "inbound.post_vendors":          "vendors",
    "inbound.post_purchase_orders":  "purchase_orders",
    "inbound.post_inventory_update": "inventory_update",
}


_V150_FLASK_ENDPOINTS = frozenset(V150_ENDPOINT_SLUGS.values())


V190_DOCKD_SLUG = "dockd.dispatch"

_V190_DOCKD_FLASK_ENDPOINTS = frozenset({
    "dockd.get_order",
    "dockd.ship_order",
    "dockd.void_ship",
    "dockd.get_item",
})


V1100_POS_SLUG = "pos.dispatch"

_V1100_POS_FLASK_ENDPOINTS = frozenset({
    "pos.availability",
    "pos.sales_order_lookup",
    "pos.validate_cart",
    "pos.checkout",
    "pos.refund",
    "pos.reference_orders",
})


def _is_inbound_request(flask_endpoint: Optional[str], path: str) -> bool:
    if flask_endpoint and flask_endpoint in V170_INBOUND_RESOURCE_BY_ENDPOINT:
        return True
    return path.startswith("/api/v1/inbound/")


def _is_outbound_request(flask_endpoint: Optional[str], path: str) -> bool:
    if flask_endpoint and flask_endpoint in _V150_FLASK_ENDPOINTS:
        return True
    return path.startswith("/api/v1/events") or path.startswith("/api/v1/snapshot")


def _is_dockd_request(flask_endpoint: Optional[str], path: str) -> bool:
    if flask_endpoint and flask_endpoint in _V190_DOCKD_FLASK_ENDPOINTS:
        return True
    return path.startswith("/api/v1/dockd/")


def _is_pos_request(flask_endpoint: Optional[str], path: str) -> bool:
    if flask_endpoint and flask_endpoint in _V1100_POS_FLASK_ENDPOINTS:
        return True
    return path.startswith("/api/v1/pos/")


def require_wms_token(f):
    @wraps(f)
    def wrapper(*args, **kwargs):
        raw = request.headers.get("X-WMS-Token")
        if not raw:
            token_cache.get_by_hash("0" * 64)
            _INVALID_LOGGER.debug("wms_token: missing header")
            return jsonify({"error": "invalid_token"}), 401
        token_hash = _hash_token(raw)
        row = token_cache.get_by_hash(token_hash)
        if not row:
            _INVALID_LOGGER.debug("wms_token: unknown hash")
            return jsonify({"error": "invalid_token"}), 401
        if row["status"] != "active":
            _INVALID_LOGGER.debug(
                "wms_token: status=%s for token_id=%s",
                row["status"], row.get("token_id"),
            )
            return jsonify({"error": "invalid_token"}), 401
        if row.get("revoked_at") is not None:
            _INVALID_LOGGER.debug(
                "wms_token: revoked_at populated for token_id=%s",
                row.get("token_id"),
            )
            return jsonify({"error": "invalid_token"}), 401
        if row.get("expires_at") and datetime.now(timezone.utc) > row["expires_at"]:
            _INVALID_LOGGER.debug(
                "wms_token: expired token_id=%s", row.get("token_id")
            )
            return jsonify({"error": "invalid_token"}), 401

        is_inbound = _is_inbound_request(request.endpoint, request.path)
        is_outbound = _is_outbound_request(request.endpoint, request.path)
        is_dockd = _is_dockd_request(request.endpoint, request.path)
        is_pos = _is_pos_request(request.endpoint, request.path)

        if is_inbound:
            if not row.get("source_system") or not row.get("inbound_resources"):
                return jsonify({"error": "cross_direction_scope_violation"}), 403
            target = V170_INBOUND_RESOURCE_BY_ENDPOINT.get(request.endpoint)
            if target is None or target not in (row.get("inbound_resources") or []):
                return jsonify({"error": "inbound_resource_scope_violation"}), 403
        elif is_outbound:
            if (
                row.get("inbound_resources")
                and not row.get("event_types")
            ):
                return jsonify({"error": "cross_direction_scope_violation"}), 403
            allowed_flask = {
                V150_ENDPOINT_SLUGS[slug]
                for slug in (row.get("endpoints") or [])
                if slug in V150_ENDPOINT_SLUGS
            }
            if request.endpoint not in allowed_flask:
                return jsonify({"error": "endpoint_scope_violation"}), 403
        elif is_dockd:
            if (
                row.get("source_system")
                or row.get("inbound_resources")
                or row.get("event_types")
            ):
                return jsonify({"error": "cross_direction_scope_violation"}), 403
            if V190_DOCKD_SLUG not in (row.get("endpoints") or []):
                return jsonify({"error": "endpoint_scope_violation"}), 403
            if request.endpoint not in _V190_DOCKD_FLASK_ENDPOINTS:
                return jsonify({"error": "endpoint_scope_violation"}), 403
        elif is_pos:
            if (
                row.get("source_system")
                or row.get("inbound_resources")
                or row.get("event_types")
            ):
                return jsonify({"error": "cross_direction_scope_violation"}), 403
            if V1100_POS_SLUG not in (row.get("endpoints") or []):
                return jsonify({"error": "endpoint_scope_violation"}), 403
            if request.endpoint not in _V1100_POS_FLASK_ENDPOINTS:
                return jsonify({"error": "endpoint_scope_violation"}), 403
        else:
            return jsonify({"error": "endpoint_scope_violation"}), 403

        g.current_token = row
        g.current_user = {"token_id": row["token_id"], "kind": "wms_token"}
        return f(*args, **kwargs)

    wrapper.__wms_token_protected__ = True
    return wrapper
