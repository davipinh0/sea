import json
import logging
import select
import threading
import time
from dataclasses import dataclass, field
from queue import Empty, Queue
from typing import Any, Optional

from . import pubsub_signing


LOGGER = logging.getLogger("webhook_dispatcher.wake")

INTEGRATION_EVENTS_CHANNEL = "integration_events_visible"
SUBSCRIPTION_EVENTS_CHANNEL = "webhook_subscription_events"

_VALID_SUBSCRIPTION_EVENT_KINDS = frozenset({
    "paused",
    "resumed",
    "deleted",
    "delivery_url_changed",
    "rate_limit_changed",
    "secret_rotated",
    "subscription_filter_changed",
    "ceiling_changed",
})


_publish_failure_count = 0
_publish_failure_count_lock = threading.Lock()


def _record_publish_failure() -> None:
    global _publish_failure_count
    with _publish_failure_count_lock:
        _publish_failure_count += 1


def get_publish_failure_count() -> int:
    with _publish_failure_count_lock:
        return _publish_failure_count


def reset_publish_failure_count() -> None:
    global _publish_failure_count
    with _publish_failure_count_lock:
        _publish_failure_count = 0


def publish_subscription_event(
    redis_url: Optional[str], subscription_id: str, event: str
) -> None:
    if not redis_url or not redis_url.startswith(("redis://", "rediss://")):
        _record_publish_failure()
        LOGGER.warning(
            "wake: publish_subscription_event no-op for %s on subscription "
            "%s; REDIS_URL is unset or malformed. Peer dispatcher workers "
            "will see the change on their next 60s refresh cycle. Set "
            "REDIS_URL in the api container env to close the gap.",
            event,
            subscription_id,
        )
        return
    try:
        key = pubsub_signing.load_key()
    except pubsub_signing.PubsubKeyConfigError as exc:
        _record_publish_failure()
        LOGGER.warning(
            "wake: SEA_PUBSUB_HMAC_KEY misconfigured (%s); refusing "
            "to publish unsigned subscription_event. Peer workers will "
            "see the change on the next 60s refresh cycle.",
            exc,
        )
        return
    try:
        import redis  # noqa: WPS433
        client = redis.Redis.from_url(redis_url)
        envelope = pubsub_signing.build_envelope(
            subscription_id, event, key
        )
        client.publish(SUBSCRIPTION_EVENTS_CHANNEL, envelope)
    except Exception as exc:  # noqa: BLE001
        _record_publish_failure()
        try:
            from urllib.parse import urlparse  # noqa: WPS433
            host = urlparse(redis_url).hostname or "<unknown>"
        except Exception:  # noqa: BLE001
            host = "<unknown>"
        LOGGER.warning(
            "wake: failed to publish %s event for subscription %s on "
            "Redis at %s (%s: %s); peer workers will observe the change "
            "on the next 60s refresh cycle",
            event,
            subscription_id,
            host,
            type(exc).__name__,
            exc,
        )


@dataclass(frozen=True)
class WakeEvent:

    kind: str
    event_id: Optional[int] = None
    subscription_id: Optional[str] = None
    subscription_event_kind: Optional[str] = None


class WakeOrchestrator:

    def __init__(
        self,
        database_url: str,
        redis_url: Optional[str],
        fallback_poll_ms: int,
        queue_maxsize: int = 0,
        listen_keepalive_s: float = 30.0,
        listen_reconnect_backoff_s: float = 1.0,
    ):
        self.database_url = database_url
        self.redis_url = redis_url
        self.fallback_poll_s = fallback_poll_ms / 1000.0
        self.queue: "Queue[WakeEvent]" = Queue(maxsize=queue_maxsize)
        self._shutdown = threading.Event()
        self._listen_conn = None
        self._pubsub = None
        self._listen_thread: Optional[threading.Thread] = None
        self._poll_thread: Optional[threading.Thread] = None
        self._pubsub_thread: Optional[threading.Thread] = None
        self._started = False
        self._lock = threading.Lock()
        self.listen_keepalive_s = listen_keepalive_s
        self.listen_reconnect_backoff_s = listen_reconnect_backoff_s
        self._notify_count = 0
        self._poll_count = 0
        self._listen_reconnect_count = 0
        self._counters_lock = threading.Lock()


    def start(self) -> None:
        with self._lock:
            if self._started:
                return
            try:
                self._open_listen_connection()
            except Exception as exc:  # noqa: BLE001
                LOGGER.warning(
                    "wake: initial LISTEN connection failed (%s); the run "
                    "loop will retry with backoff",
                    exc,
                )
                self._listen_conn = None
            self._listen_thread = self._spawn(self._run_listen, "wake-listen")
            self._poll_thread = self._spawn(self._run_fallback_poll, "wake-poll")
            self._pubsub_thread = self._spawn(self._run_pubsub, "wake-pubsub")
            self._started = True
            LOGGER.info(
                "wake orchestrator started (listen=%s, poll=%.2fs, redis=%s, "
                "listen_keepalive=%.1fs)",
                INTEGRATION_EVENTS_CHANNEL,
                self.fallback_poll_s,
                "on" if self.redis_url else "off",
                self.listen_keepalive_s,
            )

    def health_snapshot(self) -> dict:
        with self._counters_lock:
            snap = {
                "notify_count": self._notify_count,
                "poll_count": self._poll_count,
                "listen_reconnect_count": self._listen_reconnect_count,
            }
        snap["pubsub_publish_failure_count"] = get_publish_failure_count()
        return snap

    def shutdown(self) -> None:
        if self._shutdown.is_set():
            return
        self._shutdown.set()
        try:
            if self._listen_conn is not None:
                self._listen_conn.close()
        except Exception:  # noqa: BLE001
            pass
        try:
            if self._pubsub is not None:
                self._pubsub.close()
        except Exception:  # noqa: BLE001
            pass

    def join(self, timeout_s: float = 5.0) -> None:
        for thread in (
            self._listen_thread,
            self._poll_thread,
            self._pubsub_thread,
        ):
            if thread is None:
                continue
            thread.join(timeout=timeout_s)
            if thread.is_alive():
                LOGGER.warning(
                    "wake thread %s did not exit within %.1fs of shutdown; "
                    "process exit will proceed but the thread is leaked",
                    thread.name,
                    timeout_s,
                )


    def _spawn(self, target, name: str) -> threading.Thread:
        thread = threading.Thread(target=target, daemon=True, name=name)
        thread.start()
        return thread

    def _open_listen_connection(self) -> None:
        import psycopg2  # noqa: WPS433 -- localised import

        self._listen_conn = psycopg2.connect(self.database_url)
        self._listen_conn.autocommit = True
        cur = self._listen_conn.cursor()
        cur.execute(f"LISTEN {INTEGRATION_EVENTS_CHANNEL}")
        cur.close()

    def _run_listen(self) -> None:
        last_keepalive = time.monotonic()
        while not self._shutdown.is_set():
            conn = self._listen_conn
            if conn is None:
                try:
                    self._open_listen_connection()
                    conn = self._listen_conn
                    last_keepalive = time.monotonic()
                    LOGGER.info(
                        "wake: LISTEN connection (re)opened on %s",
                        INTEGRATION_EVENTS_CHANNEL,
                    )
                except Exception as exc:  # noqa: BLE001
                    LOGGER.warning(
                        "wake: LISTEN reconnect failed (%s: %s); "
                        "retrying after %.1fs backoff",
                        type(exc).__name__,
                        exc,
                        self.listen_reconnect_backoff_s,
                    )
                    if self._shutdown.wait(timeout=self.listen_reconnect_backoff_s):
                        return
                    continue

            try:
                rlist, _, _ = select.select([conn], [], [], 1.0)
            except (ValueError, OSError) as exc:
                if self._shutdown.is_set():
                    return
                LOGGER.warning(
                    "wake: LISTEN select failed (%s: %s); reconnecting",
                    type(exc).__name__,
                    exc,
                )
                self._tear_down_listen_connection()
                self._record_reconnect()
                continue

            if rlist:
                try:
                    conn.poll()
                except Exception as exc:  # noqa: BLE001
                    if self._shutdown.is_set():
                        return
                    LOGGER.warning(
                        "wake: conn.poll() raised (%s: %s); reconnecting",
                        type(exc).__name__,
                        exc,
                    )
                    self._tear_down_listen_connection()
                    self._record_reconnect()
                    continue
                while conn.notifies:
                    notify = conn.notifies.pop(0)
                    if notify.channel != INTEGRATION_EVENTS_CHANNEL:
                        continue
                    try:
                        event_id = int(notify.payload)
                    except (TypeError, ValueError):
                        LOGGER.warning(
                            "wake: malformed NOTIFY payload on %s ignored: %r",
                            INTEGRATION_EVENTS_CHANNEL,
                            notify.payload,
                        )
                        continue
                    self._record_notify()
                    self.queue.put(
                        WakeEvent(kind="fresh_event", event_id=event_id)
                    )
                last_keepalive = time.monotonic()
                continue

            if time.monotonic() - last_keepalive >= self.listen_keepalive_s:
                try:
                    cur = conn.cursor()
                    cur.execute("SELECT 1")
                    cur.close()
                    last_keepalive = time.monotonic()
                except Exception as exc:  # noqa: BLE001
                    if self._shutdown.is_set():
                        return
                    LOGGER.warning(
                        "wake: LISTEN keepalive failed (%s: %s); reconnecting",
                        type(exc).__name__,
                        exc,
                    )
                    self._tear_down_listen_connection()
                    self._record_reconnect()

    def _tear_down_listen_connection(self) -> None:
        conn = self._listen_conn
        self._listen_conn = None
        if conn is not None:
            try:
                conn.close()
            except Exception:  # noqa: BLE001
                pass

    def _record_notify(self) -> None:
        with self._counters_lock:
            self._notify_count += 1

    def _record_poll(self) -> None:
        with self._counters_lock:
            self._poll_count += 1

    def _record_reconnect(self) -> None:
        with self._counters_lock:
            self._listen_reconnect_count += 1

    def _run_fallback_poll(self) -> None:
        while True:
            timed_out = not self._shutdown.wait(timeout=self.fallback_poll_s)
            if not timed_out:
                return
            if self._shutdown.is_set():
                return
            self._record_poll()
            self.queue.put(WakeEvent(kind="poll_all"))

    def _run_pubsub(self) -> None:
        if not self.redis_url or not self.redis_url.startswith(
            ("redis://", "rediss://")
        ):
            LOGGER.info(
                "wake: no Redis URL configured; cross-worker invalidation "
                "disabled (LISTEN+poll continue working)"
            )
            return

        try:
            import redis  # noqa: WPS433 -- localised import
        except ImportError:
            LOGGER.warning(
                "wake: redis package unavailable; cross-worker invalidation "
                "disabled (LISTEN+poll continue working)"
            )
            return

        try:
            client = redis.Redis.from_url(self.redis_url)
            self._pubsub = client.pubsub(ignore_subscribe_messages=True)
            self._pubsub.subscribe(SUBSCRIPTION_EVENTS_CHANNEL)
        except Exception:  # noqa: BLE001
            LOGGER.warning(
                "wake: failed to open Redis pubsub on %s; cross-worker "
                "invalidation disabled",
                SUBSCRIPTION_EVENTS_CHANNEL,
            )
            self._pubsub = None
            return

        LOGGER.info(
            "wake: Redis pubsub subscribed on %s",
            SUBSCRIPTION_EVENTS_CHANNEL,
        )

        try:
            for message in self._pubsub.listen():
                if self._shutdown.is_set():
                    return
                if not message or message.get("type") != "message":
                    continue
                self._handle_pubsub_message(message)
        except Exception as exc:  # noqa: BLE001
            LOGGER.info(
                "wake: pubsub thread exiting (%s: %s)",
                type(exc).__name__,
                exc,
            )

    def _handle_pubsub_message(self, message: Any) -> None:
        raw = message.get("data")
        if isinstance(raw, bytes):
            try:
                raw = raw.decode("utf-8")
            except UnicodeDecodeError:
                LOGGER.warning(
                    "wake: pubsub message has non-utf-8 payload; ignored"
                )
                return
        if not isinstance(raw, str) or not raw:
            LOGGER.warning("wake: pubsub message has empty payload; ignored")
            return
        try:
            key = pubsub_signing.load_key()
        except pubsub_signing.PubsubKeyConfigError as exc:
            LOGGER.warning(
                "wake: SEA_PUBSUB_HMAC_KEY misconfigured (%s); dropping "
                "pubsub message",
                exc,
            )
            return
        data = pubsub_signing.parse_envelope(raw, key)
        if data is None:
            LOGGER.warning(
                "wake: pubsub message rejected (signature missing or "
                "invalid); dropping. raw=%r",
                raw[:200],
            )
            return
        sub_id = data.get("subscription_id")
        event_kind = data.get("event")
        if not sub_id or not isinstance(sub_id, str):
            LOGGER.warning(
                "wake: pubsub message missing subscription_id; ignored"
            )
            return
        if event_kind not in _VALID_SUBSCRIPTION_EVENT_KINDS:
            LOGGER.warning(
                "wake: pubsub message has unknown event %r; ignored "
                "(known: %s)",
                event_kind,
                sorted(_VALID_SUBSCRIPTION_EVENT_KINDS),
            )
            return
        self.queue.put(
            WakeEvent(
                kind="subscription_event",
                subscription_id=sub_id,
                subscription_event_kind=event_kind,
            )
        )
