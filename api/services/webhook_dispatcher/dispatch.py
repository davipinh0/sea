import json
import logging
import threading
import time
from dataclasses import dataclass
from queue import Empty, Queue
from typing import Any, Callable, Dict, Mapping, Optional, Sequence

import psycopg2
from psycopg2.extras import Json, RealDictCursor

from . import envelope as envelope_module
from . import http_client as http_client_module
from . import rate_limiter as rate_limiter_module
from . import retry as retry_module
from . import signing
from . import subscription_filter as subscription_filter_module
from . import wake as wake_module

HttpClient = http_client_module.HttpClient
HttpResponse = http_client_module.HttpResponse


LOGGER = logging.getLogger("webhook_dispatcher.dispatch")


_VISIBLE_AT_BUFFER_S = 2

_SUBSCRIPTION_REFRESH_S = 60.0


@dataclass(frozen=True)
class DeliveryOutcome:

    delivery_id: int
    event_id: int
    status: str
    http_status: Optional[int]
    error_kind: Optional[str]
    terminal: bool


def _row_to_event_envelope(row: Mapping[str, Any]) -> Dict[str, Any]:
    raw_ts = row["event_timestamp"]
    if hasattr(raw_ts, "isoformat"):
        ts_str = raw_ts.isoformat()
    else:
        ts_str = str(raw_ts)
    return {
        "event_id": row["event_id"],
        "event_type": row["event_type"],
        "event_version": row["event_version"],
        "event_timestamp": ts_str,
        "aggregate_type": row["aggregate_type"],
        "aggregate_external_id": row["aggregate_external_id"],
        "warehouse_id": row["warehouse_id"],
        "source_txn_id": row["source_txn_id"],
        "payload": row["payload"],
    }


def _build_filter_clauses(
    sub_filter: subscription_filter_module.SubscriptionFilter,
) -> tuple[str, list]:
    clauses: list[str] = []
    params: list = []
    if sub_filter.event_types:
        clauses.append("event_type = ANY(%s)")
        params.append(list(sub_filter.event_types))
    if sub_filter.warehouse_ids:
        clauses.append("warehouse_id = ANY(%s)")
        params.append(list(sub_filter.warehouse_ids))
    if sub_filter.aggregate_external_id_allowlist:
        clauses.append("aggregate_external_id = ANY(%s::uuid[])")
        params.append(
            [str(u) for u in sub_filter.aggregate_external_id_allowlist]
        )
    if not clauses:
        return "", []
    return " AND " + " AND ".join(clauses), params


def _count_pending(cur, subscription_id: str) -> int:
    cur.execute(
        """
        SELECT COUNT(*) FROM webhook_deliveries
         WHERE subscription_id = %s
           AND status IN ('pending', 'in_flight')
        """,
        (str(subscription_id),),
    )
    row = cur.fetchone()
    if row is None:
        return 0
    if hasattr(row, "keys"):
        return int(next(iter(row.values())))
    return int(row[0])


def _count_dlq(cur, subscription_id: str) -> int:
    cur.execute(
        """
        SELECT COUNT(*) FROM webhook_deliveries
         WHERE subscription_id = %s
           AND status = 'dlq'
        """,
        (str(subscription_id),),
    )
    row = cur.fetchone()
    if row is None:
        return 0
    if hasattr(row, "keys"):
        return int(next(iter(row.values())))
    return int(row[0])


def _maybe_auto_pause(
    cur,
    subscription_id: str,
    pending_ceiling: int,
    dlq_ceiling: int,
    after_terminal_dlq: bool,
) -> Optional[str]:
    if after_terminal_dlq:
        count = _count_dlq(cur, subscription_id)
        if count < dlq_ceiling:
            return None
        reason = "dlq_ceiling"
    else:
        count = _count_pending(cur, subscription_id)
        if count < pending_ceiling:
            return None
        reason = "pending_ceiling"

    cur.execute(
        """
        UPDATE webhook_subscriptions
           SET status = 'paused',
               pause_reason = %s,
               updated_at = NOW()
         WHERE subscription_id = %s
           AND status = 'active'
        """,
        (reason, str(subscription_id)),
    )
    if cur.rowcount > 0:
        LOGGER.critical(
            "auto-paused subscription %s: pause_reason=%s, count=%d, "
            "ceiling=%d. Triage required: open the DLQ viewer or fix "
            "the consumer's failure mode, then resume the subscription.",
            subscription_id,
            reason,
            count,
            dlq_ceiling if after_terminal_dlq else pending_ceiling,
        )
        return reason
    return None


def _has_non_terminal_delivery(cur, subscription_id: str) -> bool:
    cur.execute(
        """
        SELECT 1 FROM webhook_deliveries
         WHERE subscription_id = %s
           AND status IN ('pending', 'in_flight')
         LIMIT 1
        """,
        (str(subscription_id),),
    )
    return cur.fetchone() is not None


def _select_next_pending(cur, subscription_id: str) -> Optional[Mapping[str, Any]]:
    cur.execute(
        """
        SELECT delivery_id, event_id, attempt_number, secret_generation,
               scheduled_at
          FROM webhook_deliveries
         WHERE subscription_id = %s
           AND status = 'pending'
           AND scheduled_at <= NOW()
         ORDER BY scheduled_at ASC, delivery_id ASC
         LIMIT 1
        """,
        (str(subscription_id),),
    )
    return cur.fetchone()


def _auto_pause_for_malformed_filter(
    cur, subscription: Mapping[str, Any], exc: Exception
) -> None:
    sub_id = str(subscription.get("subscription_id"))
    raw_error = f"{type(exc).__name__}: {exc}"
    parse_error_str = (
        raw_error.replace("\\", "/").replace("\n", " ").replace("\r", " ")
    )[:512]
    cur.execute(
        """
        UPDATE webhook_subscriptions
           SET status = 'paused',
               pause_reason = 'malformed_filter',
               updated_at = NOW()
         WHERE subscription_id = %s
           AND status = 'active'
        """,
        (sub_id,),
    )
    if cur.rowcount > 0:
        LOGGER.error(
            "subscription %s has unparseable subscription_filter; "
            "auto-pausing with pause_reason='malformed_filter'. "
            "Fix the subscription_filter column via the admin "
            "endpoint and PATCH status='active' to resume. "
            "parse_error=%s",
            sub_id,
            parse_error_str,
        )
        cur.execute(
            """
            INSERT INTO audit_log
                (action_type, entity_type, entity_id, user_id,
                 warehouse_id, details)
            VALUES (%s, %s, %s, %s, %s, %s)
            """,
            (
                "WEBHOOK_SUBSCRIPTION_AUTO_PAUSE",
                "WEBHOOK_SUBSCRIPTION",
                0,
                "system",
                None,
                Json(
                    {
                        "subscription_id": sub_id,
                        "pause_reason": "malformed_filter",
                        "parse_error": parse_error_str,
                    }
                ),
            ),
        )
        cur.connection.commit()


def _select_next_fresh_event(
    cur, subscription: Mapping[str, Any]
) -> Optional[Mapping[str, Any]]:
    raw_filter = subscription.get("subscription_filter")
    try:
        parsed_filter = subscription_filter_module.parse(raw_filter)
    except Exception as exc:  # noqa: BLE001 -- pydantic + json both possible
        _auto_pause_for_malformed_filter(cur, subscription, exc)
        return None
    filter_clause, filter_params = _build_filter_clauses(parsed_filter)

    cur.execute(
        f"""
        SELECT event_id, event_type, event_version, event_timestamp,
               aggregate_type, aggregate_id, aggregate_external_id,
               warehouse_id, source_txn_id, payload
          FROM integration_events
         WHERE event_id > %s
           AND visible_at IS NOT NULL
           AND visible_at <= NOW() - INTERVAL '{_VISIBLE_AT_BUFFER_S} seconds'
           {filter_clause}
         ORDER BY event_id ASC
         LIMIT 1
        """,
        [subscription["last_delivered_event_id"]] + filter_params,
    )
    return cur.fetchone()


def _classify_request_exception(exc: Exception) -> tuple[str, str]:
    return http_client_module.classify_exception(exc)


def deliver_one(
    conn,
    subscription_id: str,
    http_client: HttpClient,
    redis_url: Optional[str] = None,
    acquire_rate_token: Optional[Callable[[int], bool]] = None,
) -> Optional[DeliveryOutcome]:
    conn.autocommit = False
    cur = conn.cursor(cursor_factory=RealDictCursor)

    select_subscription_sql = """
        SELECT subscription_id, connector_id, delivery_url,
               subscription_filter, last_delivered_event_id, status,
               pending_ceiling, dlq_ceiling, rate_limit_per_second
          FROM webhook_subscriptions
         WHERE subscription_id = %s
        """
    cur.execute(select_subscription_sql, (str(subscription_id),))
    subscription = cur.fetchone()
    if subscription is None:
        return None
    if subscription["status"] != "active":
        return None

    if acquire_rate_token is not None:
        rate = int(subscription["rate_limit_per_second"])
        conn.rollback()
        if not acquire_rate_token(rate):
            return None
        cur.execute(select_subscription_sql, (str(subscription_id),))
        subscription = cur.fetchone()
        if subscription is None or subscription["status"] != "active":
            conn.rollback()
            return None

    pending = _select_next_pending(cur, subscription_id)
    if pending is None:
        if _has_non_terminal_delivery(cur, subscription_id):
            conn.rollback()
            return None
        fresh = _select_next_fresh_event(cur, subscription)
        if fresh is None:
            conn.rollback()
            return None
        cur.execute(
            """
            INSERT INTO webhook_deliveries
                (subscription_id, event_id, attempt_number, status,
                 scheduled_at, secret_generation)
            VALUES (%s, %s, 1, 'pending', NOW(), 1)
            RETURNING delivery_id, event_id, attempt_number, secret_generation,
                      scheduled_at
            """,
            (str(subscription_id), fresh["event_id"]),
        )
        pending = cur.fetchone()

    cur.execute(
        """
        UPDATE webhook_deliveries
           SET status = 'in_flight',
               attempted_at = NOW()
         WHERE delivery_id = %s
        """,
        (pending["delivery_id"],),
    )
    conn.commit()

    cur.execute(
        """
        SELECT event_id, event_type, event_version, event_timestamp,
               aggregate_type, aggregate_id, aggregate_external_id,
               warehouse_id, source_txn_id, payload
          FROM integration_events
         WHERE event_id = %s
        """,
        (pending["event_id"],),
    )
    event_row = cur.fetchone()
    if event_row is None:
        cur.execute(
            """
            UPDATE webhook_deliveries
               SET status = 'failed',
                   completed_at = NOW(),
                   error_kind = 'unknown',
                   error_detail = 'integration_events row missing at dispatch time'
             WHERE delivery_id = %s
            """,
            (pending["delivery_id"],),
        )
        conn.commit()
        return DeliveryOutcome(
            delivery_id=pending["delivery_id"],
            event_id=pending["event_id"],
            status="failed",
            http_status=None,
            error_kind="unknown",
            terminal=False,
        )

    secret = signing.load_secret_for_signing(cur, subscription_id)
    signed = signing.sign_request(
        envelope_module.build_envelope(_row_to_event_envelope(event_row)),
        secret,
    )
    cur.execute(
        """
        UPDATE webhook_deliveries
           SET secret_generation = %s
         WHERE delivery_id = %s
        """,
        (signed.secret_generation, pending["delivery_id"]),
    )
    conn.commit()

    started = time.monotonic()
    http_status: Optional[int] = None
    error_kind: Optional[str] = None
    error_detail: Optional[str] = None

    try:
        response = http_client.send(
            url=subscription["delivery_url"],
            body=signed.body,
            signature=signed.signature,
            timestamp=signed.timestamp,
            secret_generation=signed.secret_generation,
            event_type=event_row["event_type"],
            event_id=event_row["event_id"],
            signed_body_for_assertion=signed.body,
        )
        http_status = response.status_code
        error_kind = response.error_kind
        error_detail = response.error_detail
    except (AssertionError, http_client_module.SingleSerializationViolation):
        raise
    except Exception as exc:  # noqa: BLE001
        error_kind, error_detail = _classify_request_exception(exc)

    elapsed_ms = int((time.monotonic() - started) * 1000)
    is_2xx = http_status is not None and 200 <= http_status < 300

    if is_2xx:
        cur.execute(
            """
            UPDATE webhook_deliveries
               SET status = 'succeeded',
                   completed_at = NOW(),
                   http_status = %s,
                   response_time_ms = %s
             WHERE delivery_id = %s
            """,
            (http_status, elapsed_ms, pending["delivery_id"]),
        )
        cur.execute(
            """
            UPDATE webhook_subscriptions
               SET last_delivered_event_id = %s,
                   updated_at = NOW()
             WHERE subscription_id = %s
               AND last_delivered_event_id < %s
            """,
            (event_row["event_id"], str(subscription_id), event_row["event_id"]),
        )
        conn.commit()
        return DeliveryOutcome(
            delivery_id=pending["delivery_id"],
            event_id=event_row["event_id"],
            status="succeeded",
            http_status=http_status,
            error_kind=None,
            terminal=True,
        )

    if error_kind is None:
        if http_status is not None and 400 <= http_status < 500:
            error_kind = "4xx"
        elif http_status is not None and 500 <= http_status < 600:
            error_kind = "5xx"
        else:
            error_kind = "unknown"
        if error_detail is None:
            error_detail = f"HTTP {http_status}" if http_status is not None else "no response"

    current_attempt = pending["attempt_number"]
    permanent = retry_module.is_permanent_failure(error_kind, http_status)

    if permanent and not retry_module.is_terminal_attempt(current_attempt):
        LOGGER.info(
            "fast-DLQ subscription=%s event=%s: permanent failure "
            "err=%s http=%s on attempt %d -- DLQing without retries to "
            "free the head-of-line (would have retried ~15h)",
            subscription_id,
            event_row["event_id"],
            error_kind,
            http_status,
            current_attempt,
        )

    if permanent or retry_module.is_terminal_attempt(current_attempt):
        cur.execute(
            """
            UPDATE webhook_deliveries
               SET status = 'dlq',
                   completed_at = NOW(),
                   http_status = %s,
                   response_time_ms = %s,
                   error_kind = %s,
                   error_detail = %s
             WHERE delivery_id = %s
            """,
            (
                http_status,
                elapsed_ms,
                error_kind,
                (error_detail or "")[:512],
                pending["delivery_id"],
            ),
        )
        cur.execute(
            """
            UPDATE webhook_subscriptions
               SET last_delivered_event_id = %s,
                   updated_at = NOW()
             WHERE subscription_id = %s
               AND last_delivered_event_id < %s
            """,
            (event_row["event_id"], str(subscription_id), event_row["event_id"]),
        )
        paused_reason = _maybe_auto_pause(
            cur,
            subscription_id,
            pending_ceiling=int(subscription["pending_ceiling"]),
            dlq_ceiling=int(subscription["dlq_ceiling"]),
            after_terminal_dlq=True,
        )
        conn.commit()
        if paused_reason is not None:
            wake_module.publish_subscription_event(redis_url, str(subscription_id), "paused")
        return DeliveryOutcome(
            delivery_id=pending["delivery_id"],
            event_id=event_row["event_id"],
            status="dlq",
            http_status=http_status,
            error_kind=error_kind,
            terminal=True,
        )

    next_attempt = current_attempt + 1
    delay_s = retry_module.retry_delay(next_attempt)

    cur.execute(
        """
        UPDATE webhook_deliveries
           SET status = 'failed',
               completed_at = NOW(),
               http_status = %s,
               response_time_ms = %s,
               error_kind = %s,
               error_detail = %s
         WHERE delivery_id = %s
        """,
        (
            http_status,
            elapsed_ms,
            error_kind,
            (error_detail or "")[:512],
            pending["delivery_id"],
        ),
    )
    cur.execute(
        f"""
        INSERT INTO webhook_deliveries
            (subscription_id, event_id, attempt_number, status,
             scheduled_at, secret_generation)
        VALUES (%s, %s, %s, 'pending', NOW() + INTERVAL '{delay_s} seconds', 1)
        """,
        (str(subscription_id), event_row["event_id"], next_attempt),
    )
    paused_reason = _maybe_auto_pause(
        cur,
        subscription_id,
        pending_ceiling=int(subscription["pending_ceiling"]),
        dlq_ceiling=int(subscription["dlq_ceiling"]),
        after_terminal_dlq=False,
    )
    conn.commit()
    if paused_reason is not None:
        wake_module.publish_subscription_event(redis_url, str(subscription_id), "paused")
    return DeliveryOutcome(
        delivery_id=pending["delivery_id"],
        event_id=event_row["event_id"],
        status="failed",
        http_status=http_status,
        error_kind=error_kind,
        terminal=False,
    )


def reset_orphaned_in_flight(database_url: str) -> int:
    conn = psycopg2.connect(database_url)
    try:
        conn.autocommit = False
        cur = conn.cursor()
        cur.execute(
            """
            UPDATE webhook_deliveries
               SET status = 'pending',
                   scheduled_at = NOW()
             WHERE status = 'in_flight'
            """
        )
        count = cur.rowcount
        conn.commit()
        return count
    finally:
        conn.close()


def reclaim_stale_in_flight(database_url: str, older_than_s: int) -> int:
    conn = psycopg2.connect(database_url)
    try:
        conn.autocommit = False
        cur = conn.cursor()
        cur.execute(
            """
            UPDATE webhook_deliveries
               SET status = 'pending',
                   scheduled_at = NOW()
             WHERE status = 'in_flight'
               AND attempted_at IS NOT NULL
               AND attempted_at < NOW() - make_interval(secs => %s)
            """,
            (older_than_s,),
        )
        count = cur.rowcount
        conn.commit()
        return count
    finally:
        conn.close()


class SubscriptionWorker(threading.Thread):

    def __init__(
        self,
        subscription_id: str,
        database_url: str,
        http_client: HttpClient,
        shutdown: threading.Event,
        redis_url: Optional[str] = None,
        owns_http_client: bool = False,
    ):
        super().__init__(
            daemon=True,
            name=f"webhook-dispatcher-sub-{subscription_id[:8]}",
        )
        self.subscription_id = subscription_id
        self.database_url = database_url
        self.http_client = http_client
        self.redis_url = redis_url
        self._shutdown = shutdown
        self._wake = threading.Event()
        self._evicted = threading.Event()
        self._conn = None
        self._rate_bucket: Optional[rate_limiter_module.TokenBucket] = None
        self._owns_http_client = owns_http_client

    def _acquire_rate_token(self, rate: int) -> bool:
        if self._rate_bucket is None:
            self._rate_bucket = rate_limiter_module.TokenBucket(rate)
        else:
            self._rate_bucket.set_rate(rate)
        return self._rate_bucket.acquire(timeout_s=60.0, shutdown=self._shutdown)

    def refresh_session(self) -> None:
        close = getattr(self.http_client, "close", None)
        if callable(close):
            try:
                close()
            except Exception:  # noqa: BLE001
                pass

    def signal(self) -> None:
        self._wake.set()

    def request_eviction(self) -> None:
        if self._evicted.is_set():
            return
        self._evicted.set()
        self._wake.set()
        try:
            if self._conn is not None:
                self._conn.close()
        except Exception:  # noqa: BLE001
            pass

    def run(self) -> None:
        try:
            self._conn = psycopg2.connect(self.database_url)
        except Exception as exc:  # noqa: BLE001
            LOGGER.warning(
                "subscription %s worker failed to connect to DB: %s",
                self.subscription_id,
                exc,
            )
            return
        try:
            while not self._shutdown.is_set() and not self._evicted.is_set():
                self._wake.wait(timeout=1.0)
                if self._shutdown.is_set() or self._evicted.is_set():
                    return
                self._wake.clear()
                while not self._shutdown.is_set() and not self._evicted.is_set():
                    try:
                        outcome = deliver_one(
                            self._conn,
                            self.subscription_id,
                            self.http_client,
                            redis_url=self.redis_url,
                            acquire_rate_token=self._acquire_rate_token,
                        )
                    except (
                        AssertionError,
                        http_client_module.SingleSerializationViolation,
                    ):
                        raise
                    except psycopg2.InterfaceError:
                        return
                    except Exception as exc:  # noqa: BLE001
                        msg = str(exc)
                        if "set_session cannot be used inside a transaction" in msg:
                            LOGGER.error(
                                "subscription %s connection state corrupted "
                                "(set_session inside transaction); type=%s",
                                self.subscription_id,
                                type(exc).__name__,
                            )
                        else:
                            LOGGER.warning(
                                "subscription %s deliver_one raised: %s",
                                self.subscription_id,
                                exc,
                            )
                        try:
                            self._conn.rollback()
                        except Exception:  # noqa: BLE001
                            pass
                        break
                    if outcome is None:
                        break
                    LOGGER.info(
                        "delivered subscription=%s event=%s status=%s "
                        "http=%s err=%s",
                        self.subscription_id,
                        outcome.event_id,
                        outcome.status,
                        outcome.http_status,
                        outcome.error_kind,
                    )
        finally:
            if self._evicted.is_set():
                LOGGER.info(
                    "subscription %s worker evicted (paused/deleted/"
                    "delivery_url_changed)",
                    self.subscription_id,
                )
            try:
                if self._conn is not None:
                    self._conn.close()
            except Exception:  # noqa: BLE001
                pass
            if self._owns_http_client:
                close = getattr(self.http_client, "close", None)
                if callable(close):
                    try:
                        close()
                    except Exception:  # noqa: BLE001
                        pass


class SubscriptionWorkerPool:

    def __init__(
        self,
        database_url: str,
        wake_queue: "Queue",
        http_client: Optional[HttpClient] = None,
        http_client_factory: Optional[Callable[[], HttpClient]] = None,
        refresh_interval_s: float = _SUBSCRIPTION_REFRESH_S,
        redis_url: Optional[str] = None,
    ):
        self.database_url = database_url
        self.wake_queue = wake_queue
        if http_client_factory is not None and http_client is not None:
            raise ValueError(
                "pass either http_client (shared) or http_client_factory "
                "(per-worker), not both"
            )
        self._shared_http_client = http_client
        if http_client_factory is None and http_client is None:
            http_client_factory = HttpClient
        self._http_client_factory = http_client_factory
        self.refresh_interval_s = refresh_interval_s
        self.redis_url = redis_url
        self._workers: Dict[str, SubscriptionWorker] = {}
        self._shutdown = threading.Event()
        self._refresh_thread: Optional[threading.Thread] = None
        self._fanout_thread: Optional[threading.Thread] = None
        self._lock = threading.RLock()

    @property
    def http_client(self):
        return self._shared_http_client
        self._lock = threading.RLock()

    def start(self) -> None:
        with self._lock:
            if self._refresh_thread is not None:
                return
            self._refresh_active_subscriptions()
            self._refresh_thread = threading.Thread(
                target=self._run_refresh,
                daemon=True,
                name="webhook-dispatcher-refresh",
            )
            self._refresh_thread.start()
            self._fanout_thread = threading.Thread(
                target=self._run_fanout,
                daemon=True,
                name="webhook-dispatcher-fanout",
            )
            self._fanout_thread.start()
            LOGGER.info(
                "subscription worker pool started (active=%d)",
                len(self._workers),
            )

    def shutdown(self) -> None:
        if self._shutdown.is_set():
            return
        self._shutdown.set()
        with self._lock:
            for worker in self._workers.values():
                worker.signal()

    def join(self, timeout_s: float = 30.0) -> None:
        for thread in (self._refresh_thread, self._fanout_thread):
            if thread is not None:
                thread.join(timeout=timeout_s)
        with self._lock:
            workers = list(self._workers.values())
        survivors = 0
        for worker in workers:
            worker.join(timeout=timeout_s)
            if worker.is_alive():
                survivors += 1
                LOGGER.warning(
                    "worker %s did not exit within %.1fs",
                    worker.name,
                    timeout_s,
                )
        if survivors:
            LOGGER.warning(
                "shutdown drain timed out: %d worker(s) still in flight; "
                "process will exit and abandon them (threads are daemon=True). "
                "On the next boot the orphaned in_flight rows are reset to "
                "pending unconditionally.",
                survivors,
            )
        if self._shared_http_client is not None:
            close = getattr(self._shared_http_client, "close", None)
            if callable(close):
                try:
                    close()
                except Exception:  # noqa: BLE001
                    pass

    def _refresh_active_subscriptions(self) -> None:
        try:
            conn = psycopg2.connect(self.database_url)
        except Exception as exc:  # noqa: BLE001
            LOGGER.warning("subscription refresh failed to connect: %s", exc)
            return
        try:
            cur = conn.cursor()
            cur.execute(
                "SELECT subscription_id::text FROM webhook_subscriptions "
                "WHERE status = 'active'"
            )
            active = {row[0] for row in cur.fetchall()}
        finally:
            conn.close()

        with self._lock:
            dead = [
                sub_id
                for sub_id, worker in self._workers.items()
                if not worker.is_alive()
            ]
            for sub_id in dead:
                LOGGER.warning(
                    "subscription %s worker is no longer alive; "
                    "pruning so it can respawn this cycle",
                    sub_id,
                )
                del self._workers[sub_id]

            for sub_id in active - set(self._workers.keys()):
                if self._shared_http_client is not None:
                    worker_client = self._shared_http_client
                    owns = False
                else:
                    worker_client = self._http_client_factory()
                    owns = True
                worker = SubscriptionWorker(
                    subscription_id=sub_id,
                    database_url=self.database_url,
                    http_client=worker_client,
                    shutdown=self._shutdown,
                    redis_url=self.redis_url,
                    owns_http_client=owns,
                )
                worker.start()
                worker.signal()
                self._workers[sub_id] = worker
                LOGGER.info("spawned worker for subscription %s", sub_id)

            orphans = set(self._workers.keys()) - active
            for sub_id in orphans:
                LOGGER.info(
                    "evicting orphan worker for subscription %s "
                    "(no longer in webhook_subscriptions active set)",
                    sub_id,
                )
                worker = self._workers.pop(sub_id)
                worker.request_eviction()

    def _run_refresh(self) -> None:
        while not self._shutdown.wait(timeout=self.refresh_interval_s):
            self._refresh_active_subscriptions()

    def _run_fanout(self) -> None:
        while not self._shutdown.is_set():
            try:
                event = self.wake_queue.get(timeout=0.5)
            except Empty:
                continue
            if event.kind == "subscription_event":
                with self._lock:
                    worker = self._workers.get(event.subscription_id)
                if worker is None:
                    continue
                if event.subscription_event_kind in ("paused", "deleted"):
                    worker.request_eviction()
                else:
                    if event.subscription_event_kind == "delivery_url_changed":
                        try:
                            worker.refresh_session()
                        except Exception:  # noqa: BLE001
                            pass
                    worker.signal()
                continue
            with self._lock:
                workers = list(self._workers.values())
            for worker in workers:
                worker.signal()
