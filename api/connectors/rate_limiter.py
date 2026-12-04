import logging
import random
import time
from dataclasses import dataclass, field
from typing import Optional

logger = logging.getLogger(__name__)


class CircuitOpenError(Exception):
    pass


def exponential_backoff(attempt: int, base_delay: float = 1.0, max_jitter: float = 1.0) -> float:
    return (2 ** attempt) * base_delay + random.uniform(0, max_jitter)


MAX_RETRIES_PER_CALL = 3


@dataclass
class RateLimitState:

    remaining: Optional[int] = None
    limit: Optional[int] = None
    retry_after: Optional[float] = None

    def update_from_response(self, response, remaining_header: str, limit_header: str, retry_after_header: str) -> None:
        headers = response.headers

        raw_remaining = headers.get(remaining_header)
        if raw_remaining is not None:
            try:
                self.remaining = int(raw_remaining)
            except (ValueError, TypeError):
                pass

        raw_limit = headers.get(limit_header)
        if raw_limit is not None:
            try:
                self.limit = int(raw_limit)
            except (ValueError, TypeError):
                pass

        raw_retry = headers.get(retry_after_header)
        if raw_retry is not None:
            try:
                self.retry_after = float(raw_retry)
            except (ValueError, TypeError):
                pass

    def compute_slowdown(self, slowdown_threshold: float) -> float:
        if self.remaining is None or self.limit is None or self.limit <= 0:
            return 0.0
        if self.remaining / self.limit > slowdown_threshold:
            return 0.0
        ratio = self.remaining / self.limit
        return max(0.1, 2.0 * (1.0 - ratio / slowdown_threshold))


@dataclass
class CircuitBreakerState:

    threshold: int = 5
    cooldown_seconds: int = 300
    failures: int = 0
    opened_at: Optional[float] = None

    def check(self) -> None:
        if self.opened_at is None:
            return

        elapsed = time.monotonic() - self.opened_at
        if elapsed < self.cooldown_seconds:
            remaining = int(self.cooldown_seconds - elapsed)
            raise CircuitOpenError(
                f"Circuit breaker open, {remaining}s remaining in cooldown"
            )

        logger.info("Circuit breaker entering half-open state")

    def record_success(self) -> None:
        if self.opened_at is not None:
            logger.info("Circuit breaker closed after successful call")
        self.failures = 0
        self.opened_at = None

    def record_failure(self) -> None:
        self.failures += 1
        if self.failures >= self.threshold and self.opened_at is None:
            self.opened_at = time.monotonic()
            logger.warning(
                "Circuit breaker opened after %d consecutive failures", self.failures,
            )
        elif self.opened_at is not None:
            self.opened_at = time.monotonic()
            logger.warning("Circuit breaker re-opened after half-open call failed")

    @property
    def is_open(self) -> bool:
        return self.opened_at is not None
