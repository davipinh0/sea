import logging
import threading
import time
from typing import Callable, Dict, List, Optional, Tuple

import psycopg2
from psycopg2.extras import RealDictCursor

from services.credential_vault import decrypt_string
from . import teams_adapter


LOGGER = logging.getLogger("webhook_dispatcher.dispatcher_health")


ALERT_DELIVERY_STALLED = "dispatcher.delivery_stalled"
ALERT_DLQ_GROWTH = "dispatcher.dlq_growth"
ALERT_SUBSCRIPTION_LAGGING = "dispatcher.subscription_lagging"
ALERT_SUBSCRIPTION_PAUSED = "dispatcher.subscription_paused"

ALERT_EVENT_TYPES = (
    ALERT_DELIVERY_STALLED,
    ALERT_DLQ_GROWTH,
    ALERT_SUBSCRIPTION_LAGGING,
    ALERT_SUBSCRIPTION_PAUSED,
)


AlertKey = Tuple[str, str]


def _default_send(url: str, card: dict) -> bool:
    outcome = teams_adapter.send_to_teams(url, card)
    return bool(outcome.delivered)


class HealthMonitor(threading.Thread):

    def __init__(
        self,
        database_url: str,
        *,
        check_interval_s: float = 60.0,
        stall_age_s: int = 60,
        dlq_threshold: int = 1,
        lag_threshold: int = 100,
        cooldown_s: float = 1800.0,
        shutdown: Optional[threading.Event] = None,
        send_fn: Optional[Callable[[str, dict], bool]] = None,
    ):
        super().__init__(daemon=True, name="webhook-dispatcher-health")
        self.database_url = database_url
        self.check_interval_s = check_interval_s
        self.stall_age_s = stall_age_s
        self.dlq_threshold = dlq_threshold
        self.lag_threshold = lag_threshold
        self.cooldown_s = cooldown_s
        self._shutdown = shutdown or threading.Event()
        self._send_fn = send_fn or _default_send
        self._active: Dict[AlertKey, float] = {}


    def shutdown(self) -> None:
        self._shutdown.set()

    def run(self) -> None:
        LOGGER.info(
            "dispatcher health monitor started (interval=%.0fs, stall=%ds, "
            "dlq_threshold=%d, lag_threshold=%d, cooldown=%.0fs)",
            self.check_interval_s, self.stall_age_s, self.dlq_threshold,
            self.lag_threshold, self.cooldown_s,
        )
        while not self._shutdown.wait(self.check_interval_s):
            try:
                self.run_checks()
            except Exception as exc:  # noqa: BLE001
                LOGGER.warning(
                    "dispatcher health check cycle failed (%s); will retry "
                    "next tick", exc,
                )


    def run_checks(self, _now: Optional[float] = None) -> List[AlertKey]:
        now = _now if _now is not None else time.monotonic()
        conn = psycopg2.connect(self.database_url)
        try:
            conn.autocommit = True
            cur = conn.cursor(cursor_factory=RealDictCursor)

            subscribed = self._subscribed_alert_types(cur)
            if not subscribed:
                self._active.clear()
                return []

            triggered: Dict[AlertKey, dict] = {}
            if ALERT_DELIVERY_STALLED in subscribed:
                self._collect(triggered, ALERT_DELIVERY_STALLED,
                              self._check_delivery_stalled(cur))
            if ALERT_DLQ_GROWTH in subscribed:
                self._collect(triggered, ALERT_DLQ_GROWTH,
                              self._check_dlq_growth(cur))
            if ALERT_SUBSCRIPTION_LAGGING in subscribed:
                self._collect(triggered, ALERT_SUBSCRIPTION_LAGGING,
                              self._check_subscription_lagging(cur))
            if ALERT_SUBSCRIPTION_PAUSED in subscribed:
                self._collect(triggered, ALERT_SUBSCRIPTION_PAUSED,
                              self._check_subscription_paused(cur))

            sent: List[AlertKey] = []
            for key, details in triggered.items():
                last = self._active.get(key)
                if last is None or (now - last) >= self.cooldown_s:
                    alert_type = key[0]
                    self._fan_out(cur, alert_type, details)
                    self._active[key] = now
                    sent.append(key)

            for key in [k for k in self._active if k not in triggered]:
                del self._active[key]

            return sent
        finally:
            conn.close()

    @staticmethod
    def _collect(acc: Dict[AlertKey, dict], alert_type: str, rows: List[dict]) -> None:
        for row in rows:
            sub_id = row["subscription_id"]
            acc[(alert_type, sub_id)] = {**row}


    def _subscribed_alert_types(self, cur) -> set:
        cur.execute(
            """
            SELECT DISTINCT unnest(event_filter) AS et
              FROM notification_webhooks
             WHERE enabled = TRUE
               AND channel_kind = 'teams'
            """
        )
        configured = {r["et"] for r in cur.fetchall()}
        return configured & set(ALERT_EVENT_TYPES)


    def _check_delivery_stalled(self, cur) -> List[dict]:
        cur.execute(
            """
            SELECT subscription_id::text AS subscription_id,
                   COUNT(*)::int AS stuck_count,
                   EXTRACT(EPOCH FROM (NOW() - MIN(attempted_at)))::int
                       AS oldest_age_s
              FROM webhook_deliveries
             WHERE status = 'in_flight'
               AND attempted_at IS NOT NULL
               AND attempted_at < NOW() - make_interval(secs => %s)
             GROUP BY subscription_id
            """,
            (self.stall_age_s,),
        )
        return [dict(r) for r in cur.fetchall()]

    def _check_dlq_growth(self, cur) -> List[dict]:
        cur.execute(
            """
            SELECT subscription_id::text AS subscription_id,
                   COUNT(*)::int AS dlq_count,
                   array_agg(DISTINCT error_kind) AS recent_error_kinds
              FROM webhook_deliveries
             WHERE status = 'dlq'
             GROUP BY subscription_id
            HAVING COUNT(*) >= %s
            """,
            (self.dlq_threshold,),
        )
        out = []
        for r in cur.fetchall():
            d = dict(r)
            kinds = [k for k in (d.get("recent_error_kinds") or []) if k]
            d["recent_error_kinds"] = ", ".join(sorted(kinds)) if kinds else None
            out.append(d)
        return out

    def _check_subscription_lagging(self, cur) -> List[dict]:
        cur.execute(
            """
            SELECT s.subscription_id::text AS subscription_id,
                   (SELECT COUNT(*)
                      FROM integration_events e
                     WHERE e.event_id > s.last_delivered_event_id
                       AND e.visible_at IS NOT NULL
                       AND e.visible_at <= NOW() - INTERVAL '2 seconds'
                   )::int AS lag_count
              FROM webhook_subscriptions s
             WHERE s.status = 'active'
            """
        )
        return [
            dict(r) for r in cur.fetchall()
            if (r["lag_count"] or 0) >= self.lag_threshold
        ]

    def _check_subscription_paused(self, cur) -> List[dict]:
        cur.execute(
            """
            SELECT subscription_id::text AS subscription_id,
                   pause_reason
              FROM webhook_subscriptions
             WHERE status = 'paused'
               AND pause_reason IS NOT NULL
            """
        )
        return [dict(r) for r in cur.fetchall()]


    def _fan_out(self, cur, alert_type: str, details: dict) -> None:
        cur.execute(
            """
            SELECT webhook_id, url
              FROM notification_webhooks
             WHERE enabled = TRUE
               AND channel_kind = 'teams'
               AND %s = ANY(event_filter)
            """,
            (alert_type,),
        )
        rows = cur.fetchall()
        if not rows:
            return
        try:
            card = teams_adapter.build_dispatcher_alert_card(alert_type, details)
        except ValueError as exc:
            LOGGER.error("dispatcher health: %s", exc)
            return
        for row in rows:
            webhook_id = row["webhook_id"]
            try:
                url = decrypt_string(row["url"])
            except Exception as exc:  # noqa: BLE001
                LOGGER.error(
                    "dispatcher health: webhook_id=%s URL decrypt failed "
                    "(key rotated?): %s", webhook_id, exc,
                )
                continue
            try:
                delivered = self._send_fn(url, card)
            except Exception as exc:  # noqa: BLE001 -- per-webhook isolation
                LOGGER.warning(
                    "dispatcher health: webhook_id=%s send raised for %s: %s",
                    webhook_id, alert_type, exc,
                )
                continue
            if delivered:
                LOGGER.info(
                    "dispatcher health: alerted %s on webhook_id=%s (sub=%s)",
                    alert_type, webhook_id, details.get("subscription_id"),
                )
            else:
                LOGGER.warning(
                    "dispatcher health: webhook_id=%s did not accept %s alert",
                    webhook_id, alert_type,
                )
