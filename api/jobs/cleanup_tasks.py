import logging
import os
import time
from datetime import datetime, timedelta, timezone

from sqlalchemy import text

from jobs import celery_app

logger = logging.getLogger(__name__)

LOGIN_ATTEMPTS_RETENTION = timedelta(hours=1)

WEBHOOK_DELIVERIES_RETENTION = timedelta(days=90)

WEBHOOK_DELIVERIES_CLEANUP_CHUNK_SIZE = 1000

WEBHOOK_DELIVERIES_CLEANUP_MAX_RUN_S = 600


def _cleanup_login_attempts_impl(session) -> int:
    cutoff = datetime.now(timezone.utc) - LOGIN_ATTEMPTS_RETENTION
    result = session.execute(
        text(
            "DELETE FROM login_attempts "
            "WHERE last_attempt < :cutoff "
            "AND (locked_until IS NULL OR locked_until < :cutoff)"
        ),
        {"cutoff": cutoff},
    )
    return result.rowcount or 0


def _cleanup_webhook_deliveries_impl(
    session,
    chunk_size: int = WEBHOOK_DELIVERIES_CLEANUP_CHUNK_SIZE,
    max_run_s: float = WEBHOOK_DELIVERIES_CLEANUP_MAX_RUN_S,
) -> int:
    cutoff = datetime.now(timezone.utc) - WEBHOOK_DELIVERIES_RETENTION
    deadline = time.monotonic() + max_run_s
    total_deleted = 0
    while True:
        if time.monotonic() >= deadline:
            logger.warning(
                "cleanup_webhook_deliveries hit max_run_s=%.0fs after "
                "deleting %d row(s); the next beat will pick up the "
                "remainder",
                max_run_s,
                total_deleted,
            )
            break
        result = session.execute(
            text(
                """
                DELETE FROM webhook_deliveries
                 WHERE delivery_id IN (
                     SELECT delivery_id FROM webhook_deliveries
                      WHERE status IN ('succeeded', 'dlq')
                        AND completed_at < :cutoff
                      ORDER BY delivery_id
                      LIMIT :chunk
                 )
                """
            ),
            {"cutoff": cutoff, "chunk": chunk_size},
        )
        chunk = result.rowcount or 0
        session.commit()
        total_deleted += chunk
        if chunk < chunk_size:
            break
    return total_deleted


def _cleanup_expired_webhook_secrets_impl(session) -> int:
    now = datetime.now(timezone.utc)
    result = session.execute(
        text(
            """
            DELETE FROM webhook_secrets
             WHERE generation = 2
               AND expires_at IS NOT NULL
               AND expires_at < :now
            """
        ),
        {"now": now},
    )
    return result.rowcount or 0


@celery_app.task
def cleanup_webhook_deliveries() -> dict:
    import models.database as db
    session = db.SessionLocal()
    try:
        deleted = _cleanup_webhook_deliveries_impl(session)
        session.commit()
        logger.info("cleanup_webhook_deliveries deleted %d row(s)", deleted)
        return {"deleted": deleted}
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


@celery_app.task
def cleanup_expired_webhook_secrets() -> dict:
    import models.database as db
    session = db.SessionLocal()
    try:
        deleted = _cleanup_expired_webhook_secrets_impl(session)
        session.commit()
        logger.info(
            "cleanup_expired_webhook_secrets deleted %d row(s)", deleted
        )
        return {"deleted": deleted}
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


@celery_app.task
def cleanup_login_attempts() -> dict:
    import models.database as db
    session = db.SessionLocal()
    try:
        deleted = _cleanup_login_attempts_impl(session)
        session.commit()
        logger.info("cleanup_login_attempts deleted %d stale rows", deleted)
        return {"deleted": deleted}
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


INBOUND_SOURCE_PAYLOAD_RETENTION_FLOOR_DAYS = 7
INBOUND_SOURCE_PAYLOAD_RETENTION_DEFAULT_DAYS = 90

INBOUND_RETENTION_CHUNK_SIZE = 1000
INBOUND_RETENTION_MAX_RUN_S = 600

_INBOUND_TABLES = (
    "inbound_sales_orders",
    "inbound_items",
    "inbound_customers",
    "inbound_vendors",
    "inbound_purchase_orders",
)


def get_inbound_retention_days() -> int:
    raw = os.environ.get("SEA_INBOUND_SOURCE_PAYLOAD_RETENTION_DAYS")
    if raw is None or raw.strip() == "":
        return INBOUND_SOURCE_PAYLOAD_RETENTION_DEFAULT_DAYS
    try:
        days = int(raw)
    except ValueError:
        logger.warning(
            "SEA_INBOUND_SOURCE_PAYLOAD_RETENTION_DAYS=%r is not an integer; "
            "falling back to default %d",
            raw, INBOUND_SOURCE_PAYLOAD_RETENTION_DEFAULT_DAYS,
        )
        return INBOUND_SOURCE_PAYLOAD_RETENTION_DEFAULT_DAYS
    if days < INBOUND_SOURCE_PAYLOAD_RETENTION_FLOOR_DAYS:
        logger.error(
            "SEA_INBOUND_SOURCE_PAYLOAD_RETENTION_DAYS=%d below "
            "floor %d; clamping. Boot guard should have caught this.",
            days, INBOUND_SOURCE_PAYLOAD_RETENTION_FLOOR_DAYS,
        )
        return INBOUND_SOURCE_PAYLOAD_RETENTION_FLOOR_DAYS
    return days


def _nullify_one_resource(session, table: str, retention_days: int) -> int:
    cutoff = datetime.now(timezone.utc) - timedelta(days=retention_days)
    started = time.monotonic()
    total = 0
    while True:
        if time.monotonic() - started > INBOUND_RETENTION_MAX_RUN_S:
            logger.warning(
                "inbound retention task hit per-resource wall-clock cap on %s "
                "after nullifying %d rows; next beat run resumes.", table, total,
            )
            break
        result = session.execute(
            text(
                f"WITH targets AS ( "
                f"  SELECT inbound_id FROM {table} "
                f"   WHERE received_at < :cutoff "
                f"     AND source_payload IS NOT NULL "
                f"   ORDER BY inbound_id "
                f"   LIMIT :chunk "
                f") "
                f"UPDATE {table} SET source_payload = NULL "
                f" WHERE inbound_id IN (SELECT inbound_id FROM targets)"
            ),
            {"cutoff": cutoff, "chunk": INBOUND_RETENTION_CHUNK_SIZE},
        )
        rowcount = result.rowcount or 0
        session.commit()
        total += rowcount
        if rowcount < INBOUND_RETENTION_CHUNK_SIZE:
            break
    return total


def _cleanup_inbound_source_payload_impl(session, retention_days: int) -> dict:
    summary: dict[str, dict] = {}
    for table in _INBOUND_TABLES:
        resource = table.removeprefix("inbound_")
        run_row = session.execute(
            text(
                "INSERT INTO inbound_cleanup_runs "
                "  (resource, retention_days, status) "
                "VALUES (:r, :rd, 'running') RETURNING run_id"
            ),
            {"r": resource, "rd": retention_days},
        ).fetchone()
        run_id = run_row.run_id
        session.commit()
        try:
            nullified = _nullify_one_resource(session, table, retention_days)
            session.execute(
                text(
                    "UPDATE inbound_cleanup_runs "
                    "   SET status = 'succeeded', finished_at = NOW(), "
                    "       rows_nullified = :n "
                    " WHERE run_id = :rid"
                ),
                {"n": nullified, "rid": run_id},
            )
            session.commit()
            summary[resource] = {"nullified": nullified, "status": "succeeded"}
        except Exception as exc:
            session.rollback()
            session.execute(
                text(
                    "UPDATE inbound_cleanup_runs "
                    "   SET status = 'failed', finished_at = NOW(), "
                    "       error_message = :em "
                    " WHERE run_id = :rid"
                ),
                {"em": str(exc)[:500], "rid": run_id},
            )
            session.commit()
            logger.exception(
                "inbound retention failed for %s; continuing", resource,
            )
            summary[resource] = {"status": "failed", "error": str(exc)[:200]}
    return summary


@celery_app.task
def cleanup_inbound_source_payload() -> dict:
    import models.database as db
    retention_days = get_inbound_retention_days()
    session = db.SessionLocal()
    try:
        summary = _cleanup_inbound_source_payload_impl(session, retention_days)
        logger.info(
            "cleanup_inbound_source_payload retention=%dd summary=%s",
            retention_days, summary,
        )
        return {"retention_days": retention_days, "per_resource": summary}
    finally:
        session.close()


DOCKD_IDEMPOTENCY_RETENTION = timedelta(hours=72)


def _cleanup_dockd_idempotency_impl(session) -> int:
    cutoff = datetime.now(timezone.utc) - DOCKD_IDEMPOTENCY_RETENTION
    result = session.execute(
        text(
            "DELETE FROM dockd_idempotency WHERE created_at < :cutoff"
        ),
        {"cutoff": cutoff},
    )
    return result.rowcount or 0


@celery_app.task
def cleanup_dockd_idempotency() -> dict:
    import models.database as db
    session = db.SessionLocal()
    try:
        deleted = _cleanup_dockd_idempotency_impl(session)
        session.commit()
        logger.info("cleanup_dockd_idempotency deleted %d row(s)", deleted)
        return {"deleted": deleted}
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()
