import logging
from datetime import datetime, timezone

from celery.exceptions import Ignore

from connectors import registry
from jobs import celery_app
from services.credential_vault import get_all_credentials_standalone
from services.sync_state_service import (
    DuplicateRunError,
    get_last_success_standalone,
    set_error_standalone,
    set_running_standalone,
    set_success_standalone,
)
from utils.log_sanitize import scrub_secrets

logger = logging.getLogger(__name__)

_EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)


def _run_sync(self, connector_name: str, warehouse_id: int, sync_type: str, method_name: str):
    try:
        run_id = set_running_standalone(connector_name, warehouse_id, sync_type)
    except DuplicateRunError as exc:
        logger.info("%s skipped: %s", sync_type, exc)
        raise Ignore()

    try:
        connector_cls = registry.get(connector_name)
        config = get_all_credentials_standalone(connector_name, warehouse_id)
        connector = connector_cls(config=config)

        since = get_last_success_standalone(connector_name, warehouse_id, sync_type) or _EPOCH
        method = getattr(connector, method_name)
        result = method(since=since)

        if result.success:
            applied = set_success_standalone(connector_name, warehouse_id, sync_type, run_id)
            if applied:
                logger.info(
                    "%s complete: connector=%s warehouse=%d records=%d",
                    sync_type, connector_name, warehouse_id, result.records_synced,
                )
            else:
                logger.warning(
                    "%s completed but state was taken over by a newer run; "
                    "skipping success write: connector=%s warehouse=%d records=%d",
                    sync_type, connector_name, warehouse_id, result.records_synced,
                )
        else:
            error_msg = "; ".join(result.errors) if result.errors else "sync returned success=False"
            applied = set_error_standalone(connector_name, warehouse_id, sync_type, error_msg, run_id)
            if applied:
                logger.warning(
                    "%s returned errors: connector=%s warehouse=%d errors=%s",
                    sync_type, connector_name, warehouse_id, error_msg,
                )
            else:
                logger.warning(
                    "%s errored but state was taken over by a newer run; "
                    "skipping error write: connector=%s warehouse=%d errors=%s",
                    sync_type, connector_name, warehouse_id, error_msg,
                )

        return {"success": result.success, "records_synced": result.records_synced}

    except Exception as exc:
        safe_error = scrub_secrets(exc)
        set_error_standalone(connector_name, warehouse_id, sync_type, safe_error, run_id)
        logger.error("%s failed: connector=%s error=%s", sync_type, connector_name, safe_error)
        raise self.retry(exc=exc)


@celery_app.task(bind=True, max_retries=3, default_retry_delay=30)
def sync_orders(self, connector_name: str, warehouse_id: int):
    return _run_sync(self, connector_name, warehouse_id, "orders", "sync_orders")


@celery_app.task(bind=True, max_retries=3, default_retry_delay=30)
def sync_items(self, connector_name: str, warehouse_id: int):
    return _run_sync(self, connector_name, warehouse_id, "items", "sync_items")


@celery_app.task(bind=True, max_retries=3, default_retry_delay=30)
def sync_inventory(self, connector_name: str, warehouse_id: int):
    return _run_sync(self, connector_name, warehouse_id, "inventory", "sync_inventory")


@celery_app.task(bind=True, max_retries=3, default_retry_delay=30)
def fulfillment_health_check(self, connector_name: str, warehouse_id: int):
    try:
        run_id = set_running_standalone(connector_name, warehouse_id, "fulfillment")
    except DuplicateRunError as exc:
        logger.info("fulfillment health check skipped: %s", exc)
        raise Ignore()

    try:
        connector_cls = registry.get(connector_name)
        config = get_all_credentials_standalone(connector_name, warehouse_id)
        connector = connector_cls(config=config)

        result = connector.test_connection()
        if result.connected:
            applied = set_success_standalone(connector_name, warehouse_id, "fulfillment", run_id)
            if applied:
                logger.info(
                    "fulfillment health check ok: connector=%s warehouse=%d",
                    connector_name, warehouse_id,
                )
            else:
                logger.warning(
                    "fulfillment health check ok but state was taken over; skipping write: "
                    "connector=%s warehouse=%d",
                    connector_name, warehouse_id,
                )
        else:
            set_error_standalone(connector_name, warehouse_id, "fulfillment", result.message, run_id)
            logger.warning(
                "fulfillment health check failed: connector=%s message=%s",
                connector_name, result.message,
            )

        return {"success": result.connected, "message": result.message}

    except Exception as exc:
        safe_error = scrub_secrets(exc)
        set_error_standalone(connector_name, warehouse_id, "fulfillment", safe_error, run_id)
        logger.error("fulfillment health check failed: connector=%s error=%s", connector_name, safe_error)
        raise self.retry(exc=exc)


@celery_app.task(bind=True, max_retries=3, default_retry_delay=30)
def push_fulfillment(self, connector_name: str, warehouse_id: int, order_id: str, tracking: str, carrier: str):
    try:
        run_id = set_running_standalone(connector_name, warehouse_id, "fulfillment")
    except DuplicateRunError as exc:
        logger.info("fulfillment skipped: %s", exc)
        raise Ignore()

    try:
        connector_cls = registry.get(connector_name)
        config = get_all_credentials_standalone(connector_name, warehouse_id)
        connector = connector_cls(config=config)

        result = connector.push_fulfillment(order_id=order_id, tracking=tracking, carrier=carrier)

        if result.success:
            applied = set_success_standalone(connector_name, warehouse_id, "fulfillment", run_id)
            if applied:
                logger.info(
                    "push_fulfillment complete: connector=%s order=%s external_id=%s",
                    connector_name, order_id, result.external_id,
                )
            else:
                logger.warning(
                    "push_fulfillment succeeded but state was taken over; skipping write: "
                    "connector=%s order=%s external_id=%s",
                    connector_name, order_id, result.external_id,
                )
        else:
            error_msg = result.error or "push returned success=False"
            set_error_standalone(connector_name, warehouse_id, "fulfillment", error_msg, run_id)
            logger.warning(
                "push_fulfillment returned error: connector=%s order=%s error=%s",
                connector_name, order_id, error_msg,
            )

        return {"success": result.success, "external_id": result.external_id}

    except Exception as exc:
        safe_error = scrub_secrets(exc)
        set_error_standalone(connector_name, warehouse_id, "fulfillment", safe_error, run_id)
        logger.error("push_fulfillment failed: connector=%s order=%s error=%s", connector_name, order_id, safe_error)
        raise self.retry(exc=exc)
