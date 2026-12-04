import logging
import os
import signal
import sys
import time
from typing import Optional

from . import dispatch as dispatch_module
from . import dispatcher_health as health_module
from . import env_validator
from . import wake as wake_module


LOGGER = logging.getLogger("webhook_dispatcher")


HEARTBEAT_INTERVAL_S = 5
HEARTBEAT_FILE_DEFAULT = "/tmp/webhook-dispatcher-heartbeat"

RECLAIM_CHECK_INTERVAL_S = 30


class WebhookDispatcher:

    def __init__(
        self,
        heartbeat_file: Optional[str] = None,
        enabled: Optional[bool] = None,
    ):
        self.heartbeat_file = heartbeat_file or os.environ.get(
            "DISPATCHER_HEARTBEAT_FILE", HEARTBEAT_FILE_DEFAULT
        )
        self._enabled_override = enabled
        self._shutdown = False
        self._last_heartbeat_monotonic = 0.0
        self._wake: Optional[wake_module.WakeOrchestrator] = None
        self._pool: Optional[dispatch_module.SubscriptionWorkerPool] = None
        self._health: Optional[health_module.HealthMonitor] = None
        self._database_url: Optional[str] = None
        self._inflight_reclaim_s: int = 0
        self._last_reclaim_monotonic = 0.0

    @property
    def enabled(self) -> bool:
        if self._enabled_override is not None:
            return self._enabled_override
        return os.environ.get("DISPATCHER_ENABLED", "true").lower() != "false"

    def run(self):
        env_validator.validate_or_die()
        self._install_signal_handlers()

        if not self.enabled:
            LOGGER.critical(
                "dispatcher kill-switch active: DISPATCHER_ENABLED=false; "
                "this container will write heartbeats but perform no dispatch. "
                "Set DISPATCHER_ENABLED=true (or unset) and restart to resume."
            )
        else:
            database_url = os.environ.get(
                "DISPATCHER_DATABASE_URL"
            ) or os.environ["DATABASE_URL"]
            self._database_url = database_url
            self._inflight_reclaim_s = env_validator.int_var(
                "DISPATCHER_INFLIGHT_RECLAIM_S"
            )
            try:
                reset_count = dispatch_module.reset_orphaned_in_flight(database_url)
            except Exception as exc:  # noqa: BLE001
                LOGGER.error(
                    "failed to reset orphaned in_flight rows on boot: %s; "
                    "continuing -- dispatch will pick up pending rows but "
                    "any stuck in_flight rows will not retry until the next "
                    "successful boot",
                    exc,
                )
            else:
                if reset_count:
                    LOGGER.info(
                        "boot recovery: reset %d orphaned in_flight row(s) "
                        "to pending",
                        reset_count,
                    )
            self._wake = wake_module.WakeOrchestrator(
                database_url=database_url,
                redis_url=os.environ.get("REDIS_URL"),
                fallback_poll_ms=env_validator.int_var(
                    "DISPATCHER_FALLBACK_POLL_MS"
                ),
            )
            self._wake.start()
            timeout_s = (
                env_validator.int_var("DISPATCHER_HTTP_TIMEOUT_MS") / 1000.0
            )
            connect_timeout_s = (
                env_validator.int_var("DISPATCHER_HTTP_CONNECT_TIMEOUT_MS")
                / 1000.0
            )
            read_timeout_s = (
                env_validator.int_var("DISPATCHER_HTTP_READ_TIMEOUT_MS")
                / 1000.0
            )

            def _http_client_factory():
                return dispatch_module.HttpClient(
                    timeout_s=timeout_s,
                    connect_timeout_s=connect_timeout_s,
                    read_timeout_s=read_timeout_s,
                )

            self._pool = dispatch_module.SubscriptionWorkerPool(
                database_url=database_url,
                wake_queue=self._wake.queue,
                redis_url=os.environ.get("REDIS_URL"),
                http_client_factory=_http_client_factory,
            )
            self._pool.start()
            self._health = health_module.HealthMonitor(
                database_url=database_url,
                check_interval_s=float(
                    env_validator.int_var("DISPATCHER_HEALTH_CHECK_INTERVAL_S")
                ),
                stall_age_s=env_validator.int_var("DISPATCHER_HEALTH_STALL_S"),
                dlq_threshold=env_validator.int_var(
                    "DISPATCHER_HEALTH_DLQ_THRESHOLD"
                ),
                lag_threshold=env_validator.int_var(
                    "DISPATCHER_HEALTH_LAG_THRESHOLD"
                ),
                cooldown_s=float(
                    env_validator.int_var("DISPATCHER_HEALTH_ALERT_COOLDOWN_S")
                ),
            )
            self._health.start()
            LOGGER.info(
                "webhook-dispatcher started (heartbeat=%s); D5 dispatch loop "
                "running (per-subscription workers + fanout from wake queue); "
                "health monitor active.",
                self.heartbeat_file,
            )

        try:
            while not self._shutdown:
                self._write_heartbeat()
                self._maybe_reclaim_stale_in_flight()
                time.sleep(1.0)
        finally:
            drain_s = float(env_validator.int_var(
                "DISPATCHER_SHUTDOWN_DRAIN_S"
            ))
            if self._health is not None:
                LOGGER.info("webhook-dispatcher shutting down health monitor")
                self._health.shutdown()
                self._health.join(timeout=drain_s)
            if self._pool is not None:
                LOGGER.info(
                    "webhook-dispatcher shutting down worker pool "
                    "(drain timeout %.1fs)",
                    drain_s,
                )
                self._pool.shutdown()
                self._pool.join(timeout_s=drain_s)
            if self._wake is not None:
                LOGGER.info("webhook-dispatcher shutting down wake threads")
                self._wake.shutdown()
                self._wake.join(timeout_s=drain_s)
            LOGGER.info("webhook-dispatcher exiting")

    def _install_signal_handlers(self):
        signal.signal(signal.SIGTERM, lambda *_a: self._request_shutdown("SIGTERM"))
        signal.signal(signal.SIGINT, lambda *_a: self._request_shutdown("SIGINT"))

    def _request_shutdown(self, reason: str):
        LOGGER.info("shutdown requested (%s)", reason)
        self._shutdown = True

    def _maybe_reclaim_stale_in_flight(self):
        if not self._database_url:
            return
        now = time.monotonic()
        if (now - self._last_reclaim_monotonic) < RECLAIM_CHECK_INTERVAL_S:
            return
        self._last_reclaim_monotonic = now
        try:
            reclaimed = dispatch_module.reclaim_stale_in_flight(
                self._database_url, self._inflight_reclaim_s
            )
        except Exception as exc:  # noqa: BLE001
            LOGGER.warning(
                "stale in_flight reaper failed this cycle (%s); will retry "
                "on the next tick",
                exc,
            )
            return
        if reclaimed:
            LOGGER.warning(
                "reaped %d stale in_flight webhook delivery row(s) older "
                "than %ds back to pending; a delivery wedged without "
                "completing -- check the dispatcher logs for the stuck "
                "subscription",
                reclaimed,
                self._inflight_reclaim_s,
            )

    def _write_heartbeat(self):
        now = time.monotonic()
        if (now - self._last_heartbeat_monotonic) < HEARTBEAT_INTERVAL_S:
            return
        try:
            with open(self.heartbeat_file, "w") as f:
                f.write(str(int(time.time())))
        except OSError:
            LOGGER.warning("failed to write heartbeat to %s", self.heartbeat_file)
        self._last_heartbeat_monotonic = now


def main():
    logging.basicConfig(
        level=os.environ.get("DISPATCHER_LOG_LEVEL", "INFO"),
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )
    dispatcher = WebhookDispatcher()
    dispatcher.run()


if __name__ == "__main__":
    main()
