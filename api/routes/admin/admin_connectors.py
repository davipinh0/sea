from flask import g, jsonify

from connectors import registry
from connectors.url_guard import BlockedDestinationError
from middleware.auth_middleware import require_admin_or_page_permission, require_auth
from middleware.db import with_db
from routes.admin import admin_bp
from schemas.connectors import DeleteCredentialsRequest, SaveCredentialsRequest, TestConnectionRequest
from services import credential_vault
from services import sync_state_service
from services.audit_service import write_audit_log
from services.rate_limit import limiter
from utils.validation import validate_body

VALID_SYNC_TYPES = ("orders", "items", "inventory", "fulfillment")


@admin_bp.route("/connectors", methods=["GET"])
@require_auth
@require_admin_or_page_permission("integrations")
def list_connectors():
    connectors = registry.list_all()
    result = []
    for name, cls in connectors.items():
        instance = cls(config={})
        result.append({
            "name": name,
            "config_schema": instance.get_config_schema(),
            "capabilities": instance.get_capabilities(),
        })
    return jsonify({"connectors": result})


@admin_bp.route("/connectors/<connector_name>/config-schema", methods=["GET"])
@require_auth
@require_admin_or_page_permission("integrations")
def get_config_schema(connector_name):
    try:
        cls = registry.get(connector_name)
    except KeyError:
        return jsonify({"error": f"Conector '{connector_name}' não encontrado"}), 404

    instance = cls(config={})
    return jsonify({
        "name": connector_name,
        "config_schema": instance.get_config_schema(),
        "capabilities": instance.get_capabilities(),
    })


@admin_bp.route("/connectors/<connector_name>/credentials", methods=["POST"])
@require_auth
@require_admin_or_page_permission("integrations")
@limiter.limit("10 per minute")
@validate_body(SaveCredentialsRequest)
@with_db
def save_credentials(connector_name, validated):
    try:
        registry.get(connector_name)
    except KeyError:
        return jsonify({"error": f"Conector '{connector_name}' não encontrado"}), 404

    warehouse_id = validated.warehouse_id
    for key, value in validated.credentials.items():
        credential_vault.store_credential(connector_name, warehouse_id, key, value)

    g.db.commit()
    return jsonify({
        "message": "Credenciais salvas",
        "connector": connector_name,
        "warehouse_id": warehouse_id,
        "keys": list(validated.credentials.keys()),
    })


@admin_bp.route("/connectors/<connector_name>/credentials", methods=["GET"])
@require_auth
@require_admin_or_page_permission("integrations")
@with_db
def get_credentials(connector_name):
    from flask import request
    warehouse_id = request.args.get("warehouse_id", type=int)
    if not warehouse_id:
        return jsonify({"error": "O parâmetro warehouse_id é obrigatório"}), 400

    try:
        registry.get(connector_name)
    except KeyError:
        return jsonify({"error": f"Conector '{connector_name}' não encontrado"}), 404

    from sqlalchemy import text
    rows = g.db.execute(
        text("""
            SELECT credential_key, created_at, updated_at FROM connector_credentials
            WHERE connector_name = :name AND warehouse_id = :wid
        """),
        {"name": connector_name, "wid": warehouse_id},
    ).fetchall()

    return jsonify({
        "connector": connector_name,
        "warehouse_id": warehouse_id,
        "credentials": [
            {
                "key": row.credential_key,
                "value": "****",
                "created_at": row.created_at.isoformat() if row.created_at else None,
                "updated_at": row.updated_at.isoformat() if row.updated_at else None,
            }
            for row in rows
        ],
    })


@admin_bp.route("/connectors/<connector_name>/test", methods=["POST"])
@require_auth
@require_admin_or_page_permission("integrations")
@limiter.limit("10 per minute")
@validate_body(TestConnectionRequest)
@with_db
def test_connection(connector_name, validated):
    try:
        cls = registry.get(connector_name)
    except KeyError:
        return jsonify({"error": f"Conector '{connector_name}' não encontrado"}), 404

    warehouse_id = validated.warehouse_id
    credentials = credential_vault.get_all_credentials(connector_name, warehouse_id)

    connector = cls(config=credentials)
    try:
        result = connector.test_connection()
    except BlockedDestinationError as exc:
        return jsonify({
            "connector": connector_name,
            "warehouse_id": warehouse_id,
            "connected": False,
            "error": "blocked_destination",
            "message": str(exc),
        }), 400

    return jsonify({
        "connector": connector_name,
        "warehouse_id": warehouse_id,
        "connected": result.connected,
        "message": result.message,
    })


@admin_bp.route("/connectors/<connector_name>/credentials", methods=["DELETE"])
@require_auth
@require_admin_or_page_permission("integrations")
@validate_body(DeleteCredentialsRequest)
@with_db
def remove_credentials(connector_name, validated):
    try:
        registry.get(connector_name)
    except KeyError:
        return jsonify({"error": f"Conector '{connector_name}' não encontrado"}), 404

    credential_vault.delete_all_credentials(connector_name, validated.warehouse_id)
    g.db.commit()

    return jsonify({
        "message": "Credenciais excluídas",
        "connector": connector_name,
        "warehouse_id": validated.warehouse_id,
    })


@admin_bp.route("/connectors/<connector_name>/sync-status", methods=["GET"])
@require_auth
@require_admin_or_page_permission("integrations")
@with_db
def get_sync_status(connector_name):
    from flask import request
    warehouse_id = request.args.get("warehouse_id", type=int)
    if not warehouse_id:
        return jsonify({"error": "O parâmetro warehouse_id é obrigatório"}), 400

    try:
        registry.get(connector_name)
    except KeyError:
        return jsonify({"error": f"Conector '{connector_name}' não encontrado"}), 404

    states = sync_state_service.get_all_sync_states(connector_name, warehouse_id)
    return jsonify({
        "connector": connector_name,
        "warehouse_id": warehouse_id,
        "sync_states": states,
    })


@admin_bp.route("/connectors/<connector_name>/sync-reset", methods=["POST"])
@require_auth
@require_admin_or_page_permission("integrations")
@limiter.limit("10 per minute")
@with_db
def reset_sync_state(connector_name):
    from flask import request
    data = request.get_json(silent=True) or {}
    warehouse_id = data.get("warehouse_id")
    if not warehouse_id:
        return jsonify({"error": "warehouse_id é obrigatório"}), 400
    sync_type = data.get("sync_type")
    if sync_type is not None and sync_type not in VALID_SYNC_TYPES:
        return jsonify({
            "error": f"sync_type inválido '{sync_type}'. Deve ser um de: {', '.join(VALID_SYNC_TYPES)}",
        }), 400

    try:
        registry.get(connector_name)
    except KeyError:
        return jsonify({"error": f"Conector '{connector_name}' não encontrado"}), 404

    wid_int = int(warehouse_id)
    count = sync_state_service.reset_running(connector_name, wid_int, sync_type)

    write_audit_log(
        g.db,
        action_type="SYNC_RESET",
        entity_type="CONNECTOR",
        entity_id=wid_int,
        user_id=g.current_user["username"],
        warehouse_id=wid_int,
        details={
            "connector": connector_name,
            "sync_type": sync_type,
            "rows_reset": count,
        },
    )

    g.db.commit()

    return jsonify({
        "message": "Reset",
        "connector": connector_name,
        "warehouse_id": wid_int,
        "sync_type": sync_type,
        "rows_reset": count,
    })


@admin_bp.route("/connectors/<connector_name>/sync/<sync_type>", methods=["POST"])
@require_auth
@require_admin_or_page_permission("integrations")
@limiter.limit("20 per minute")
@with_db
def trigger_sync(connector_name, sync_type):
    from flask import request
    data = request.get_json(silent=True) or {}
    warehouse_id = data.get("warehouse_id") or request.args.get("warehouse_id", type=int)
    if not warehouse_id:
        return jsonify({"error": "warehouse_id é obrigatório"}), 400

    if sync_type not in VALID_SYNC_TYPES:
        return jsonify({
            "error": f"sync_type inválido '{sync_type}'. Deve ser um de: {', '.join(VALID_SYNC_TYPES)}",
        }), 400

    try:
        registry.get(connector_name)
    except KeyError:
        return jsonify({"error": f"Conector '{connector_name}' não encontrado"}), 404

    current = sync_state_service.get_sync_state(connector_name, warehouse_id, sync_type)
    if current and current.get("sync_status") == "running":
        from sqlalchemy import text as _text
        row = g.db.execute(
            _text(
                "SELECT running_since FROM sync_state "
                "WHERE connector_name = :n AND warehouse_id = :w AND sync_type = :t"
            ),
            {"n": connector_name, "w": warehouse_id, "t": sync_type},
        ).fetchone()
        from datetime import datetime, timezone
        cutoff = datetime.now(timezone.utc) - sync_state_service.RUNNING_TIMEOUT
        is_stale = (
            row is not None
            and row.running_since is not None
            and row.running_since < cutoff
        )
        if not is_stale:
            return jsonify({
                "error": "Sincronização já em andamento",
                "connector": connector_name,
                "warehouse_id": warehouse_id,
                "sync_type": sync_type,
            }), 409

    from jobs.sync_tasks import sync_orders, sync_items, sync_inventory, fulfillment_health_check
    task_map = {
        "orders": sync_orders,
        "items": sync_items,
        "inventory": sync_inventory,
        "fulfillment": fulfillment_health_check,
    }
    task = task_map[sync_type]
    async_result = task.delay(connector_name, warehouse_id)

    return jsonify({
        "message": "Sincronização na fila",
        "task_id": async_result.id,
        "connector": connector_name,
        "warehouse_id": warehouse_id,
        "sync_type": sync_type,
    }), 202
