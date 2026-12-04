import logging
import os
import sys
from typing import Optional


LOGGER = logging.getLogger("webhook_dispatcher.env_validator")


_RANGE_VARS = [
    ("DISPATCHER_HTTP_TIMEOUT_MS", 1000, 60000, 10000),
    ("DISPATCHER_HTTP_CONNECT_TIMEOUT_MS", 100, 60000, 5000),
    ("DISPATCHER_HTTP_READ_TIMEOUT_MS", 100, 60000, 8000),
    ("DISPATCHER_FALLBACK_POLL_MS", 500, 10000, 2000),
    ("DISPATCHER_SHUTDOWN_DRAIN_S", 1, 300, 30),
    ("DISPATCHER_INFLIGHT_RECLAIM_S", 30, 3600, 120),
    ("DISPATCHER_HEALTH_CHECK_INTERVAL_S", 10, 3600, 60),
    ("DISPATCHER_HEALTH_STALL_S", 10, 3600, 60),
    ("DISPATCHER_HEALTH_DLQ_THRESHOLD", 1, 1_000_000, 1),
    ("DISPATCHER_HEALTH_LAG_THRESHOLD", 1, 10_000_000, 100),
    ("DISPATCHER_HEALTH_ALERT_COOLDOWN_S", 60, 86_400, 1800),
    ("DISPATCHER_MAX_CONCURRENT_POSTS", 1, 100, 16),
    ("DISPATCHER_MAX_PENDING_HARD_CAP", 1000, 10_000_000, 50_000),
    ("DISPATCHER_MAX_DLQ_HARD_CAP", 100, 1_000_000, 5_000),
]


_REQUIRED_VARS_WHEN_ENABLED = [
    (
        "REDIS_URL",
        "REDIS_URL is required when the dispatcher is enabled. The "
        "admin handlers publish cross-worker invalidation messages on "
        "this URL; an unset value silently no-ops every publish and "
        "leaves peer workers on stale subscription state. Set REDIS_URL "
        "in .env (or set DISPATCHER_ENABLED=false to use the kill "
        "switch). Same authenticated URL shape as CELERY_BROKER_URL.",
    ),
    (
        "SEA_PUBSUB_HMAC_KEY",
        "SEA_PUBSUB_HMAC_KEY is required when the dispatcher is "
        "enabled. The webhook_subscription_events Redis channel is "
        "HMAC-signed (#227); an unset key would let a Redis-side "
        "attacker forge eviction or secret_rotated messages. "
        "Generate with: python -c \"import secrets; "
        "print(secrets.token_hex(32))\"",
    ),
]


class DispatcherEnvError(RuntimeError):
    pass


def _read_str(name: str) -> Optional[str]:
    return os.environ.get(name)


def bool_var(name: str, default: bool = False) -> bool:
    raw = _read_str(name)
    if raw is None:
        return default
    return raw.lower() == "true"


def int_var(name: str) -> int:
    raw = _read_str(name)
    if raw is None or raw == "":
        for var_name, _lo, _hi, default in _RANGE_VARS:
            if var_name == name:
                return default
        raise DispatcherEnvError(
            f"{name} is not a registered range-validated env var; "
            f"add it to _RANGE_VARS in env_validator.py"
        )
    return int(raw)


def _validate_range(name: str, lo: int, hi: int) -> None:
    raw = _read_str(name)
    if raw is None or raw == "":
        return
    try:
        value = int(raw)
    except ValueError:
        raise DispatcherEnvError(
            f"{name}={raw!r} is not a valid integer; allowed range is "
            f"[{lo}, {hi}]"
        )
    if value < lo or value > hi:
        raise DispatcherEnvError(
            f"{name}={value} is out of range; allowed range is "
            f"[{lo}, {hi}]. The bounds are the floor that catches "
            f"misconfigurations the application code can recover from "
            f"if any tunable were to be unbounded."
        )


def _is_production() -> bool:
    return os.environ.get("FLASK_ENV", "").lower() == "production"


def _validate_combinations() -> None:
    allow_http = bool_var("SEA_ALLOW_HTTP_WEBHOOKS", default=False)
    allow_internal = bool_var("SEA_ALLOW_INTERNAL_WEBHOOKS", default=False)

    if allow_http and allow_internal:
        raise DispatcherEnvError(
            "refusing to boot: SEA_ALLOW_HTTP_WEBHOOKS=true AND "
            "SEA_ALLOW_INTERNAL_WEBHOOKS=true. The combination opens "
            "an SSRF path into the VPC by relaxing both the HTTPS-only "
            "scheme check and the dispatch-time private-range guard. "
            "Each var has dev/CI use cases on its own; the combination "
            "has no legitimate use case."
        )

    if allow_internal and _is_production():
        raise DispatcherEnvError(
            "refusing to boot: SEA_ALLOW_INTERNAL_WEBHOOKS=true with "
            "FLASK_ENV=production. The dispatch-time DNS resolution + "
            "private-range reject is the security boundary against "
            "DNS-rebinding and split-horizon DNS attacks; disabling it "
            "in production is operator error."
        )

    timeout_ms = int_var("DISPATCHER_HTTP_TIMEOUT_MS")
    connect_ms = int_var("DISPATCHER_HTTP_CONNECT_TIMEOUT_MS")
    read_ms = int_var("DISPATCHER_HTTP_READ_TIMEOUT_MS")
    if connect_ms > timeout_ms or read_ms > timeout_ms:
        raise DispatcherEnvError(
            "refusing to boot: each of DISPATCHER_HTTP_CONNECT_TIMEOUT_MS "
            f"({connect_ms}) and DISPATCHER_HTTP_READ_TIMEOUT_MS "
            f"({read_ms}) must be <= DISPATCHER_HTTP_TIMEOUT_MS "
            f"({timeout_ms}). The wall-clock cap dominates; a per-op "
            "cap larger than it is unreachable defense (#237)."
        )

    if allow_http and _is_production():
        LOGGER.critical(
            "SEA_ALLOW_HTTP_WEBHOOKS=true with FLASK_ENV=production: "
            "the dispatcher will accept http:// delivery URLs in this "
            "deployment. This relaxes the v1.6.0 HTTPS-only policy. "
            "Set SEA_ALLOW_HTTP_WEBHOOKS=false (or unset) and restart "
            "to re-enable the policy."
        )


def _dispatcher_enabled() -> bool:
    return os.environ.get("DISPATCHER_ENABLED", "true").lower() != "false"


def _validate_required() -> None:
    if not _dispatcher_enabled():
        return
    for name, message in _REQUIRED_VARS_WHEN_ENABLED:
        raw = _read_str(name)
        if raw is None or raw == "":
            raise DispatcherEnvError(
                f"refusing to boot: {name} is unset. {message}"
            )
    from . import pubsub_signing  # noqa: WPS433 -- localised import

    try:
        pubsub_signing.load_key()
    except pubsub_signing.PubsubKeyConfigError as exc:
        raise DispatcherEnvError(f"refusing to boot: {exc}")


def validate_or_die() -> None:
    for name, lo, hi, _default in _RANGE_VARS:
        _validate_range(name, lo, hi)
    _validate_required()
    _validate_combinations()
