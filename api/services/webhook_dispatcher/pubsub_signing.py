import hashlib
import hmac
import json
import os
from typing import Optional


_KEY_ENV_VAR = "SEA_PUBSUB_HMAC_KEY"
_PLACEHOLDER_KEYS = frozenset(
    {
        "replace-me-with-secrets-token-hex-32",
        "replace-me-with-openssl-rand-hex-32",
    }
)
_MIN_KEY_BYTES = 32


class PubsubKeyConfigError(RuntimeError):
    pass


def load_key() -> bytes:
    raw = os.environ.get(_KEY_ENV_VAR)
    if raw is None or not raw.strip():
        raise PubsubKeyConfigError(
            f"{_KEY_ENV_VAR} is unset; the dispatcher refuses to "
            "publish or accept cross-worker pubsub messages without "
            "an HMAC key. Generate with: python -c \"import secrets; "
            "print(secrets.token_hex(32))\""
        )
    if raw.strip() in _PLACEHOLDER_KEYS:
        raise PubsubKeyConfigError(
            f"{_KEY_ENV_VAR} is set to the .env.example placeholder; "
            "a deployment with this value would let any attacker "
            "with the same .env.example value forge messages. "
            "Generate a real key with: python -c \"import secrets; "
            "print(secrets.token_hex(32))\""
        )
    encoded = raw.encode("utf-8")
    if len(encoded) < _MIN_KEY_BYTES:
        raise PubsubKeyConfigError(
            f"{_KEY_ENV_VAR} is shorter than {_MIN_KEY_BYTES} bytes; "
            "the dispatcher refuses keys that fall below the "
            "documented entropy floor. Generate with: python -c "
            "\"import secrets; print(secrets.token_hex(32))\""
        )
    return encoded


def canonical_payload(subscription_id: str, event: str) -> str:
    return json.dumps(
        {"subscription_id": subscription_id, "event": event},
        sort_keys=True,
        separators=(",", ":"),
    )


def sign_payload(payload: str, key: bytes) -> str:
    return hmac.new(key, payload.encode("utf-8"), hashlib.sha256).hexdigest()


def verify_payload(payload: str, signature: str, key: bytes) -> bool:
    expected = sign_payload(payload, key)
    return hmac.compare_digest(expected, signature)


def build_envelope(subscription_id: str, event: str, key: bytes) -> str:
    payload = canonical_payload(subscription_id, event)
    return json.dumps(
        {"sig": sign_payload(payload, key), "payload": payload},
        separators=(",", ":"),
    )


def parse_envelope(raw: str, key: bytes) -> Optional[dict]:
    try:
        outer = json.loads(raw)
    except (TypeError, ValueError):
        return None
    if not isinstance(outer, dict):
        return None
    sig = outer.get("sig")
    payload = outer.get("payload")
    if not isinstance(sig, str) or not isinstance(payload, str):
        return None
    if not verify_payload(payload, sig, key):
        return None
    try:
        inner = json.loads(payload)
    except (TypeError, ValueError):
        return None
    if not isinstance(inner, dict):
        return None
    return inner
