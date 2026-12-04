import json
import logging
import os
import threading
import time
from typing import Dict, Optional, Tuple

from sqlalchemy import text

import models.database as _db

LOGGER = logging.getLogger(__name__)

TTL_SECONDS = 60

INVALIDATION_CHANNEL = "wms_token_events"

PG_NOTIFY_REVOCATION_CHANNEL = "wms_token_revocations"


_cache: Dict[str, Tuple[Optional[dict], float]] = {}
_lock = threading.Lock()

_redis_publisher = None
_subscriber_thread: Optional[threading.Thread] = None
_subscriber_started = threading.Event()

_pg_listen_thread: Optional[threading.Thread] = None
_pg_listen_started = threading.Event()
_pg_listen_stop = threading.Event()


def _fetch_by_hash(token_hash: str) -> Optional[dict]:
    session = _db.SessionLocal()
    try:
        row = session.execute(
            text(
                """
                SELECT token_id, token_name, token_hash, warehouse_ids,
                       event_types, endpoints, connector_id, status,
                       source_system, inbound_resources, mapping_override,
                       mapping_overrides,
                       created_at, rotated_at, expires_at, revoked_at,
                       last_used_at
                  FROM wms_tokens
                 WHERE token_hash = :h
                """
            ),
            {"h": token_hash},
        ).fetchone()
    finally:
        session.close()
    if row is None:
        return None
    return {
        "token_id": row.token_id,
        "token_name": row.token_name,
        "token_hash": row.token_hash,
        "warehouse_ids": list(row.warehouse_ids) if row.warehouse_ids else [],
        "event_types": list(row.event_types) if row.event_types else [],
        "endpoints": list(row.endpoints) if row.endpoints else [],
        "connector_id": row.connector_id,
        "status": row.status,
        "source_system": row.source_system,
        "inbound_resources": list(row.inbound_resources) if row.inbound_resources else [],
        "mapping_override": row.mapping_override,
        "mapping_overrides": dict(row.mapping_overrides) if row.mapping_overrides else {},
        "created_at": row.created_at,
        "rotated_at": row.rotated_at,
        "expires_at": row.expires_at,
        "revoked_at": row.revoked_at,
        "last_used_at": row.last_used_at,
    }


def get_by_hash(token_hash: str) -> Optional[dict]:
    now = time.monotonic()
    with _lock:
        entry = _cache.get(token_hash)
        if entry is not None:
            row, fetched_at = entry
            if now - fetched_at < TTL_SECONDS:
                return row
    row = _fetch_by_hash(token_hash)
    with _lock:
        _cache[token_hash] = (row, time.monotonic())
    return row


def clear() -> None:
    with _lock:
        _cache.clear()


def _invalidate_token_id_local(token_id: int) -> None:
    with _lock:
        to_drop = [
            h for h, (row, _) in _cache.items()
            if row and row.get("token_id") == token_id
        ]
        for h in to_drop:
            del _cache[h]


def invalidate(token_id: int) -> None:
    _invalidate_token_id_local(int(token_id))
    if _redis_publisher is None:
        return
    try:
        _redis_publisher.publish(
            INVALIDATION_CHANNEL,
            json.dumps({"token_id": int(token_id)}),
        )
    except Exception:  # noqa: BLE001 -- best effort; TTL is the backstop
        LOGGER.warning(
            "token_cache: pubsub publish failed for token_id=%s; "
            "relying on TTL backstop",
            token_id,
        )


def start_invalidation_subscriber(redis_url: Optional[str]) -> None:
    global _redis_publisher, _subscriber_thread
    if _subscriber_started.is_set():
        return
    if not redis_url or not redis_url.startswith(("redis://", "rediss://")):
        LOGGER.info(
            "token_cache: no redis URL; invalidation pubsub disabled "
            "(TTL %ds is the only revocation path)",
            TTL_SECONDS,
        )
        _subscriber_started.set()
        return
    try:
        import redis  # noqa: WPS433 -- localised to avoid import cost in tests
    except ImportError:
        LOGGER.warning(
            "token_cache: redis package unavailable; invalidation "
            "pubsub disabled (TTL %ds is the only revocation path)",
            TTL_SECONDS,
        )
        _subscriber_started.set()
        return

    try:
        _redis_publisher = redis.Redis.from_url(redis_url)
        sub_client = redis.Redis.from_url(redis_url)
        pubsub = sub_client.pubsub(ignore_subscribe_messages=True)
        pubsub.subscribe(INVALIDATION_CHANNEL)
    except Exception:  # noqa: BLE001
        LOGGER.warning(
            "token_cache: failed to open Redis pubsub connection; "
            "invalidation falls back to %ds TTL",
            TTL_SECONDS,
        )
        _redis_publisher = None
        _subscriber_started.set()
        return

    def _run():
        try:
            for message in pubsub.listen():
                if not message or message.get("type") != "message":
                    continue
                try:
                    payload = message.get("data")
                    if isinstance(payload, bytes):
                        payload = payload.decode("utf-8")
                    data = json.loads(payload) if payload else {}
                    tid = data.get("token_id")
                    if tid is not None:
                        _invalidate_token_id_local(int(tid))
                except Exception:  # noqa: BLE001
                    LOGGER.warning(
                        "token_cache: malformed pubsub message ignored"
                    )
        except Exception as exc:  # noqa: BLE001
            LOGGER.info(
                "token_cache: invalidation subscriber exiting (%s: %s)",
                type(exc).__name__,
                exc,
            )

    _subscriber_thread = threading.Thread(
        target=_run,
        daemon=True,
        name="wms-token-cache-subscriber",
    )
    _subscriber_thread.start()
    _subscriber_started.set()
    LOGGER.info(
        "token_cache: invalidation subscriber started on channel %s",
        INVALIDATION_CHANNEL,
    )


def start_pg_listen_subscriber(database_url: Optional[str]) -> None:
    global _pg_listen_thread
    if _pg_listen_started.is_set():
        return
    if not database_url:
        LOGGER.info(
            "token_cache: no database URL; pg LISTEN disabled "
            "(direct-DB revokes fall back to %ds TTL)",
            TTL_SECONDS,
        )
        _pg_listen_started.set()
        return

    try:
        import psycopg2  # noqa: WPS433 -- localised to keep test boot light
        from psycopg2 import extensions as _ext  # noqa: WPS433
    except ImportError:
        LOGGER.warning(
            "token_cache: psycopg2 unavailable; pg LISTEN disabled "
            "(direct-DB revokes fall back to %ds TTL)",
            TTL_SECONDS,
        )
        _pg_listen_started.set()
        return

    try:
        conn = psycopg2.connect(database_url)
        conn.set_isolation_level(_ext.ISOLATION_LEVEL_AUTOCOMMIT)
        cur = conn.cursor()
        cur.execute(f"LISTEN {PG_NOTIFY_REVOCATION_CHANNEL}")
    except Exception:  # noqa: BLE001
        LOGGER.warning(
            "token_cache: failed to open pg LISTEN connection; "
            "direct-DB revokes fall back to %ds TTL",
            TTL_SECONDS,
        )
        _pg_listen_started.set()
        return

    def _run():
        import select
        try:
            while not _pg_listen_stop.is_set():
                rlist, _, _ = select.select([conn], [], [], 1.0)
                if not rlist:
                    continue
                conn.poll()
                while conn.notifies:
                    notify = conn.notifies.pop(0)
                    try:
                        token_id = int(notify.payload)
                    except (TypeError, ValueError):
                        LOGGER.warning(
                            "token_cache: malformed pg NOTIFY payload "
                            "ignored: %r",
                            notify.payload,
                        )
                        continue
                    _invalidate_token_id_local(token_id)
        except Exception as exc:  # noqa: BLE001
            LOGGER.info(
                "token_cache: pg LISTEN subscriber exiting (%s: %s)",
                type(exc).__name__,
                exc,
            )
        finally:
            try:
                conn.close()
            except Exception:  # noqa: BLE001
                pass

    _pg_listen_thread = threading.Thread(
        target=_run,
        daemon=True,
        name="wms-token-cache-pg-listen",
    )
    _pg_listen_thread.start()
    _pg_listen_started.set()
    LOGGER.info(
        "token_cache: pg LISTEN subscriber started on channel %s",
        PG_NOTIFY_REVOCATION_CHANNEL,
    )


def _testing_override_ttl(new_ttl_seconds: float) -> None:
    global TTL_SECONDS
    TTL_SECONDS = new_ttl_seconds


def _testing_reset_subscriber() -> None:
    global _redis_publisher, _subscriber_thread, _pg_listen_thread
    _subscriber_started.clear()
    _redis_publisher = None
    _subscriber_thread = None
    _pg_listen_stop.set()
    _pg_listen_started.clear()
    _pg_listen_thread = None
    _pg_listen_stop.clear()
