import logging
import time
from abc import ABC, abstractmethod
from datetime import datetime
from typing import Optional

import requests
from pydantic import BaseModel, Field, field_validator

from utils.log_sanitize import scrub_secrets

CONNECTION_MESSAGE_MAX_LEN = 500

_ALLOWED_MESSAGE_CHARS = frozenset(
    chr(c) for c in range(0x20, 0x7F)
) | {"\t", "\n", "\r"}


def _sanitize_connection_message(value: str) -> str:
    if value is None:
        return ""
    cleaned = "".join(ch for ch in str(value) if ch in _ALLOWED_MESSAGE_CHARS)
    cleaned = scrub_secrets(cleaned)
    if len(cleaned) > CONNECTION_MESSAGE_MAX_LEN:
        cleaned = cleaned[: CONNECTION_MESSAGE_MAX_LEN - 3] + "..."
    return cleaned

from connectors.rate_limiter import (
    MAX_RETRIES_PER_CALL,
    CircuitBreakerState,
    CircuitOpenError,
    RateLimitState,
    exponential_backoff,
)
from urllib.parse import urlsplit as _urlsplit

from connectors.url_guard import BlockedDestinationError, assert_url_allowed, pinned_host

logger = logging.getLogger(__name__)


class SyncResult(BaseModel):

    success: bool = Field(..., description="True if the sync completed without fatal errors")
    records_synced: int = Field(0, ge=0, description="Number of records successfully synced")
    errors: list[str] = Field(default_factory=list, description="Non-fatal error messages encountered during sync")


class PushResult(BaseModel):

    success: bool = Field(..., description="True if the push was accepted by the external system")
    external_id: Optional[str] = Field(None, description="ID assigned by the external system, if any")
    error: Optional[str] = Field(None, description="Error message if the push failed")


class ConnectionResult(BaseModel):

    connected: bool = Field(..., description="True if the connection test succeeded")
    message: str = Field(..., description="Human-readable status message")

    @field_validator("message", mode="before")
    @classmethod
    def _clamp_message(cls, v):
        return _sanitize_connection_message(v)


class BaseConnector(ABC):

    rate_limit_remaining_header: str = "X-RateLimit-Remaining"
    rate_limit_limit_header: str = "X-RateLimit-Limit"
    retry_after_header: str = "Retry-After"

    circuit_breaker_threshold: int = 5
    circuit_breaker_cooldown: int = 300

    rate_limit_slowdown_threshold: float = 0.1

    def __init__(self, config: dict):
        self.config = config
        self._rate_limit = RateLimitState()
        self._circuit_breaker = CircuitBreakerState(
            threshold=self.circuit_breaker_threshold,
            cooldown_seconds=self.circuit_breaker_cooldown,
        )

    def make_request(self, method: str, url: str, **kwargs) -> requests.Response:
        pinned_ip = assert_url_allowed(url)
        request_hostname = (_urlsplit(url).hostname or "").lower()

        self._circuit_breaker.check()

        slowdown = self._rate_limit.compute_slowdown(self.rate_limit_slowdown_threshold)
        if slowdown > 0:
            logger.info("Rate limit slowdown: waiting %.2fs", slowdown)
            time.sleep(slowdown)

        if self._rate_limit.retry_after and self._rate_limit.retry_after > 0:
            wait = self._rate_limit.retry_after
            self._rate_limit.retry_after = None
            logger.info("Honoring Retry-After: waiting %.2fs", wait)
            time.sleep(wait)

        last_exception = None
        with pinned_host(request_hostname, pinned_ip):
            for attempt in range(MAX_RETRIES_PER_CALL):
                try:
                    response = requests.request(method, url, **kwargs)
                except requests.RequestException as exc:
                    last_exception = exc
                    logger.warning(
                        "Request error on attempt %d: %s", attempt + 1, exc,
                    )
                    self._circuit_breaker.record_failure()
                    if attempt + 1 < MAX_RETRIES_PER_CALL:
                        time.sleep(exponential_backoff(attempt))
                    continue

                self._rate_limit.update_from_response(
                    response,
                    self.rate_limit_remaining_header,
                    self.rate_limit_limit_header,
                    self.retry_after_header,
                )

                if response.status_code in (429, 503) and attempt + 1 < MAX_RETRIES_PER_CALL:
                    if self._rate_limit.retry_after and self._rate_limit.retry_after > 0:
                        delay = self._rate_limit.retry_after
                        self._rate_limit.retry_after = None
                    else:
                        delay = exponential_backoff(attempt)
                    logger.info(
                        "Got %d, retrying in %.2fs (attempt %d/%d)",
                        response.status_code, delay, attempt + 1, MAX_RETRIES_PER_CALL,
                    )
                    time.sleep(delay)
                    continue

                if response.status_code < 500:
                    self._circuit_breaker.record_success()
                else:
                    self._circuit_breaker.record_failure()

                return response

            self._circuit_breaker.record_failure()
            if last_exception is not None:
                raise last_exception
            return response

    @abstractmethod
    def sync_orders(self, since: datetime) -> SyncResult:
        pass

    @abstractmethod
    def sync_items(self, since: datetime) -> SyncResult:
        pass

    @abstractmethod
    def sync_inventory(self, since: datetime) -> SyncResult:
        pass

    @abstractmethod
    def push_fulfillment(self, order_id: str, tracking: str, carrier: str) -> PushResult:
        pass

    @abstractmethod
    def test_connection(self) -> ConnectionResult:
        pass

    @abstractmethod
    def get_config_schema(self) -> dict:
        pass

    @abstractmethod
    def get_capabilities(self) -> list[str]:
        pass
