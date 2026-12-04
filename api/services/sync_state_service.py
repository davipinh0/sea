import uuid
from datetime import datetime, timedelta, timezone
from typing import Optional

from flask import g
from sqlalchemy import text


VALID_SYNC_TYPES = ("orders", "items", "inventory", "fulfillment")

ERROR_THRESHOLD = 3

RUNNING_TIMEOUT = timedelta(hours=1)


class DuplicateRunError(Exception):
    pass


def _row_to_dict(row):
    if not row:
        return None
    return {
        "connector_name": row.connector_name,
        "warehouse_id": row.warehouse_id,
        "sync_type": row.sync_type,
        "sync_status": row.sync_status,
        "last_synced_at": row.last_synced_at.isoformat() if row.last_synced_at else None,
        "last_success_at": row.last_success_at.isoformat() if row.last_success_at else None,
        "last_error_at": row.last_error_at.isoformat() if row.last_error_at else None,
        "last_error_message": row.last_error_message,
        "consecutive_errors": row.consecutive_errors,
    }


def _execute(session, stmt, params):
    return session.execute(stmt, params)


def get_sync_state(connector_name: str, warehouse_id: int, sync_type: str) -> Optional[dict]:
    row = g.db.execute(
        text("""
            SELECT connector_name, warehouse_id, sync_type, sync_status,
                   last_synced_at, last_success_at, last_error_at,
                   last_error_message, consecutive_errors
            FROM sync_state
            WHERE connector_name = :name AND warehouse_id = :wid AND sync_type = :type
        """),
        {"name": connector_name, "wid": warehouse_id, "type": sync_type},
    ).fetchone()
    return _row_to_dict(row)


def get_all_sync_states(connector_name: str, warehouse_id: int) -> list[dict]:
    rows = g.db.execute(
        text("""
            SELECT connector_name, warehouse_id, sync_type, sync_status,
                   last_synced_at, last_success_at, last_error_at,
                   last_error_message, consecutive_errors
            FROM sync_state
            WHERE connector_name = :name AND warehouse_id = :wid
            ORDER BY sync_type
        """),
        {"name": connector_name, "wid": warehouse_id},
    ).fetchall()
    return [_row_to_dict(r) for r in rows]


def _set_running_impl(session, connector_name: str, warehouse_id: int, sync_type: str) -> str:
    row = session.execute(
        text("""
            SELECT sync_status, running_since FROM sync_state
            WHERE connector_name = :name AND warehouse_id = :wid AND sync_type = :type
        """),
        {"name": connector_name, "wid": warehouse_id, "type": sync_type},
    ).fetchone()

    if row and row.sync_status == "running":
        cutoff = datetime.now(timezone.utc) - RUNNING_TIMEOUT
        if row.running_since is None or row.running_since > cutoff:
            raise DuplicateRunError(
                f"Sync already running: {connector_name}/{warehouse_id}/{sync_type}"
            )

    new_run_id = str(uuid.uuid4())
    session.execute(
        text("""
            INSERT INTO sync_state (connector_name, warehouse_id, sync_type,
                                    sync_status, running_since, run_id, updated_at)
            VALUES (:name, :wid, :type, 'running', NOW(), :run_id, NOW())
            ON CONFLICT (connector_name, warehouse_id, sync_type)
            DO UPDATE SET sync_status = 'running',
                          running_since = NOW(),
                          run_id = :run_id,
                          updated_at = NOW()
        """),
        {"name": connector_name, "wid": warehouse_id, "type": sync_type, "run_id": new_run_id},
    )
    return new_run_id


def set_running(connector_name: str, warehouse_id: int, sync_type: str) -> str:
    return _set_running_impl(g.db, connector_name, warehouse_id, sync_type)


def set_success(connector_name: str, warehouse_id: int, sync_type: str) -> None:
    now = datetime.now(timezone.utc)
    g.db.execute(
        text("""
            INSERT INTO sync_state (connector_name, warehouse_id, sync_type, sync_status,
                                     running_since, run_id, last_synced_at, last_success_at,
                                     consecutive_errors, updated_at)
            VALUES (:name, :wid, :type, 'idle', NULL, NULL, :now, :now, 0, :now)
            ON CONFLICT (connector_name, warehouse_id, sync_type)
            DO UPDATE SET sync_status = 'idle',
                          running_since = NULL,
                          run_id = NULL,
                          last_synced_at = :now,
                          last_success_at = :now,
                          consecutive_errors = 0,
                          updated_at = :now
        """),
        {"name": connector_name, "wid": warehouse_id, "type": sync_type, "now": now},
    )


def set_error(connector_name: str, warehouse_id: int, sync_type: str, error_message: str) -> None:
    now = datetime.now(timezone.utc)
    row = g.db.execute(
        text("""
            SELECT consecutive_errors FROM sync_state
            WHERE connector_name = :name AND warehouse_id = :wid AND sync_type = :type
        """),
        {"name": connector_name, "wid": warehouse_id, "type": sync_type},
    ).fetchone()
    current_errors = row.consecutive_errors if row else 0
    new_errors = current_errors + 1
    new_status = "error" if new_errors >= ERROR_THRESHOLD else "idle"

    g.db.execute(
        text("""
            INSERT INTO sync_state (connector_name, warehouse_id, sync_type, sync_status,
                                     running_since, run_id, last_synced_at, last_error_at,
                                     last_error_message, consecutive_errors, updated_at)
            VALUES (:name, :wid, :type, :status, NULL, NULL, :now, :now, :msg, :errors, :now)
            ON CONFLICT (connector_name, warehouse_id, sync_type)
            DO UPDATE SET sync_status = :status,
                          running_since = NULL,
                          run_id = NULL,
                          last_synced_at = :now,
                          last_error_at = :now,
                          last_error_message = :msg,
                          consecutive_errors = :errors,
                          updated_at = :now
        """),
        {
            "name": connector_name, "wid": warehouse_id, "type": sync_type,
            "status": new_status, "now": now, "msg": error_message, "errors": new_errors,
        },
    )


def reset_running(connector_name: str, warehouse_id: int, sync_type: Optional[str] = None) -> int:
    if sync_type is None:
        result = g.db.execute(
            text("""
                UPDATE sync_state
                SET sync_status = 'idle', running_since = NULL, run_id = NULL, updated_at = NOW()
                WHERE connector_name = :name AND warehouse_id = :wid
                  AND sync_status = 'running'
            """),
            {"name": connector_name, "wid": warehouse_id},
        )
    else:
        result = g.db.execute(
            text("""
                UPDATE sync_state
                SET sync_status = 'idle', running_since = NULL, run_id = NULL, updated_at = NOW()
                WHERE connector_name = :name AND warehouse_id = :wid
                  AND sync_type = :type AND sync_status = 'running'
            """),
            {"name": connector_name, "wid": warehouse_id, "type": sync_type},
        )
    return result.rowcount


def _standalone_session():
    import models.database as db
    return db.SessionLocal()


def set_running_standalone(connector_name: str, warehouse_id: int, sync_type: str) -> str:
    session = _standalone_session()
    try:
        run_id = _set_running_impl(session, connector_name, warehouse_id, sync_type)
        session.commit()
        return run_id
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def set_success_standalone(
    connector_name: str, warehouse_id: int, sync_type: str, run_id: str
) -> bool:
    session = _standalone_session()
    try:
        now = datetime.now(timezone.utc)
        result = session.execute(
            text("""
                UPDATE sync_state
                SET sync_status = 'idle',
                    running_since = NULL,
                    run_id = NULL,
                    last_synced_at = :now,
                    last_success_at = :now,
                    consecutive_errors = 0,
                    updated_at = :now
                WHERE connector_name = :name
                  AND warehouse_id = :wid
                  AND sync_type = :type
                  AND run_id = :run_id
            """),
            {
                "name": connector_name, "wid": warehouse_id, "type": sync_type,
                "now": now, "run_id": run_id,
            },
        )
        session.commit()
        return result.rowcount > 0
    finally:
        session.close()


def set_error_standalone(
    connector_name: str, warehouse_id: int, sync_type: str, error_message: str, run_id: str
) -> bool:
    session = _standalone_session()
    try:
        now = datetime.now(timezone.utc)
        row = session.execute(
            text("""
                SELECT consecutive_errors FROM sync_state
                WHERE connector_name = :name AND warehouse_id = :wid AND sync_type = :type
                  AND run_id = :run_id
            """),
            {
                "name": connector_name, "wid": warehouse_id, "type": sync_type,
                "run_id": run_id,
            },
        ).fetchone()
        if row is None:
            session.commit()
            return False
        current_errors = row.consecutive_errors
        new_errors = current_errors + 1
        new_status = "error" if new_errors >= ERROR_THRESHOLD else "idle"

        result = session.execute(
            text("""
                UPDATE sync_state
                SET sync_status = :status,
                    running_since = NULL,
                    run_id = NULL,
                    last_synced_at = :now,
                    last_error_at = :now,
                    last_error_message = :msg,
                    consecutive_errors = :errors,
                    updated_at = :now
                WHERE connector_name = :name
                  AND warehouse_id = :wid
                  AND sync_type = :type
                  AND run_id = :run_id
            """),
            {
                "name": connector_name, "wid": warehouse_id, "type": sync_type,
                "status": new_status, "now": now, "msg": error_message, "errors": new_errors,
                "run_id": run_id,
            },
        )
        session.commit()
        return result.rowcount > 0
    finally:
        session.close()


def get_last_success_standalone(connector_name: str, warehouse_id: int, sync_type: str) -> Optional[datetime]:
    session = _standalone_session()
    try:
        row = session.execute(
            text("""
                SELECT last_success_at FROM sync_state
                WHERE connector_name = :name AND warehouse_id = :wid AND sync_type = :type
            """),
            {"name": connector_name, "wid": warehouse_id, "type": sync_type},
        ).fetchone()
        return row.last_success_at if row else None
    finally:
        session.close()
