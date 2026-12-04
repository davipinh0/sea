import os
from urllib.parse import urlparse, urlunparse

from flask import g, request
from flask_limiter import Limiter

DEFAULT_LIMITS = ["300 per minute"]


def _rate_limit_key() -> str:
    try:
        token = getattr(g, "current_token", None)
        if token and token.get("token_id") is not None:
            return f"token:{token['token_id']}"
    except Exception:
        pass
    try:
        user = getattr(g, "current_user", None)
        if user and user.get("user_id") is not None:
            return f"user:{user['user_id']}"
    except Exception:
        pass
    user_id = _token_user_id()
    if user_id is not None:
        return f"user:{user_id}"
    return f"ip:{request.remote_addr or 'unknown'}"


def _token_user_id():
    from services.auth_service import decode_token
    from services.cookie_auth import AUTH_COOKIE_NAME

    header = request.headers.get("Authorization", "")
    token = header[7:].strip() if header.startswith("Bearer ") else None
    token = token or request.cookies.get(AUTH_COOKIE_NAME)
    if not token:
        return None
    payload = decode_token(token)
    if not isinstance(payload, dict):
        return None
    return payload.get("user_id")


def _resolve_storage_uri() -> str:
    broker = os.getenv("CELERY_BROKER_URL", "")
    if not broker.startswith(("redis://", "rediss://")):
        return "memory://"
    parsed = urlparse(broker)
    parsed = parsed._replace(path="/1")
    return urlunparse(parsed)


limiter = Limiter(
    key_func=_rate_limit_key,
    default_limits=DEFAULT_LIMITS,
    storage_uri=_resolve_storage_uri(),
    strategy="fixed-window",
)


def init_limiter(app) -> Limiter:
    limiter.init_app(app)
    return limiter


def get_limiter() -> Limiter:
    return limiter
