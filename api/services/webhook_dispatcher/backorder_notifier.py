import logging
import os
import threading
from typing import Any, Dict, Optional

import psycopg2
from psycopg2.extras import RealDictCursor

from services.credential_vault import decrypt_string
from services.webhook_dispatcher.teams_adapter import (
    build_adaptive_card,
    send_to_teams,
)


LOGGER = logging.getLogger("webhook_dispatcher.backorder_notifier")


_SEA_BASE_URL_ENV = "SEA_ADMIN_BASE_URL"


def _resolve_base_url() -> str:
    return os.environ.get(_SEA_BASE_URL_ENV, "")


def dispatch_backorder_notification(
    *,
    event_type: str,
    payload: Dict[str, Any],
    warehouse_id: int,
    database_url: Optional[str] = None,
) -> threading.Thread:
    if database_url is None:
        database_url = os.environ.get("DATABASE_URL", "")

    thread = threading.Thread(
        target=_dispatch,
        kwargs={
            "event_type":   event_type,
            "payload":      payload,
            "warehouse_id": warehouse_id,
            "database_url": database_url,
            "sea_base_url": _resolve_base_url(),
        },
        daemon=True,
        name=f"backorder-notifier-{event_type}-{warehouse_id}",
    )
    thread.start()
    return thread


def _dispatch(
    *,
    event_type: str,
    payload: Dict[str, Any],
    warehouse_id: int,
    database_url: str,
    sea_base_url: str,
) -> None:
    try:
        if not database_url:
            LOGGER.warning(
                "backorder_notifier: skipping dispatch for event_type=%s "
                "warehouse_id=%d -- DATABASE_URL unset",
                event_type, warehouse_id,
            )
            return

        webhooks = _load_matching_webhooks(
            database_url=database_url,
            event_type=event_type,
            warehouse_id=warehouse_id,
        )
        if not webhooks:
            LOGGER.info(
                "backorder_notifier: no enabled webhooks for "
                "event_type=%s warehouse_id=%d",
                event_type, warehouse_id,
            )
            return

        card = build_adaptive_card(
            event_type, payload, sea_base_url=sea_base_url
        )
        for webhook in webhooks:
            try:
                _send_one(webhook, event_type, card)
            except Exception as exc:  # noqa: BLE001 -- per-webhook isolation
                LOGGER.exception(
                    "backorder_notifier: webhook_id=%s send raised: %s",
                    webhook.get("webhook_id"), exc,
                )
    except Exception as exc:  # noqa: BLE001 -- isolate thread
        LOGGER.exception(
            "backorder_notifier: unhandled error dispatching event_type=%s "
            "warehouse_id=%d: %s",
            event_type, warehouse_id, exc,
        )


def _load_matching_webhooks(
    *,
    database_url: str,
    event_type: str,
    warehouse_id: int,
) -> list:
    conn = psycopg2.connect(database_url)
    try:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(
                """
                SELECT webhook_id, warehouse_id, channel_kind, url,
                       event_filter, enabled, secret, external_id
                  FROM notification_webhooks
                 WHERE warehouse_id = %s
                   AND enabled = TRUE
                   AND %s = ANY(event_filter)
                """,
                (warehouse_id, event_type),
            )
            return cur.fetchall()
    finally:
        conn.close()


def _send_one(webhook: Dict[str, Any], event_type: str, card: Dict[str, Any]) -> None:
    webhook_id = webhook.get("webhook_id")
    channel_kind = webhook.get("channel_kind")
    if channel_kind != "teams":
        LOGGER.warning(
            "backorder_notifier: skipping webhook_id=%s -- "
            "channel_kind=%r is not supported",
            webhook_id, channel_kind,
        )
        return
    try:
        plaintext_url = decrypt_string(webhook["url"])
    except Exception as exc:  # noqa: BLE001
        LOGGER.error(
            "backorder_notifier: webhook_id=%s URL decrypt failed: %s "
            "(stranded by an encryption-key rotation?)",
            webhook_id, exc,
        )
        return
    outcome = send_to_teams(plaintext_url, card)
    if outcome.delivered:
        LOGGER.info(
            "backorder_notifier: webhook_id=%s event_type=%s delivered "
            "(status=%s)",
            webhook_id, event_type, outcome.status_code,
        )
    else:
        LOGGER.warning(
            "backorder_notifier: webhook_id=%s event_type=%s failed "
            "(kind=%s status=%s detail=%s)",
            webhook_id, event_type, outcome.error_kind,
            outcome.status_code, outcome.error_detail,
        )
