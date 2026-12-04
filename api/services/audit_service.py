import json

from flask import g, has_request_context
from sqlalchemy import text


def write_audit_log(db, action_type, entity_type, entity_id, user_id, warehouse_id, details=None, device_id=None):
    proof = g.get("auth_proof") if has_request_context() else None
    if proof:
        details = {**(details or {}), "autenticacao": proof}
    reason = g.get("change_reason") if has_request_context() else None
    if reason:
        details = {**(details or {}), "motivo": reason}
    result = db.execute(
        text(
            """
            INSERT INTO audit_log (action_type, entity_type, entity_id, user_id, warehouse_id, details, device_id)
            VALUES (:action_type, :entity_type, :entity_id, :user_id, :warehouse_id, :details, :device_id)
            RETURNING log_id
            """
        ),
        {
            "action_type": action_type,
            "entity_type": entity_type,
            "entity_id": entity_id,
            "user_id": user_id,
            "warehouse_id": warehouse_id,
            "details": json.dumps(details) if details else None,
            "device_id": device_id,
        },
    )
    return result.fetchone()[0]
