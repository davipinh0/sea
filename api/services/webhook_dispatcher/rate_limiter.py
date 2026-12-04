import threading
import time
from typing import Optional


class TokenBucket:

    def __init__(self, rate_per_second: int):
        if rate_per_second <= 0:
            raise ValueError("rate_per_second must be a positive integer")
        self._rate = float(rate_per_second)
        self._capacity = float(rate_per_second)
        self._tokens = float(rate_per_second)
        self._last_refill = time.monotonic()
        self._lock = threading.Lock()

    @property
    def rate(self) -> int:
        return int(self._rate)

    def _refill_locked(self) -> None:
        now = time.monotonic()
        elapsed = now - self._last_refill
        if elapsed > 0:
            self._tokens = min(self._capacity, self._tokens + elapsed * self._rate)
            self._last_refill = now

    def set_rate(self, rate_per_second: int) -> None:
        if rate_per_second <= 0:
            raise ValueError("rate_per_second must be a positive integer")
        with self._lock:
            if int(self._rate) == rate_per_second:
                return
            self._rate = float(rate_per_second)
            self._capacity = float(rate_per_second)
            if self._tokens > self._capacity:
                self._tokens = self._capacity
            self._last_refill = time.monotonic()

    def acquire(
        self,
        timeout_s: float = 5.0,
        shutdown: Optional[threading.Event] = None,
    ) -> bool:
        deadline = time.monotonic() + timeout_s
        while True:
            if shutdown is not None and shutdown.is_set():
                return False
            with self._lock:
                self._refill_locked()
                if self._tokens >= 1.0:
                    self._tokens -= 1.0
                    return True
                deficit = 1.0 - self._tokens
                wait_for_one = deficit / self._rate
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return False
            sleep_for = min(wait_for_one, remaining, 0.5)
            if shutdown is not None:
                if shutdown.wait(timeout=sleep_for):
                    return False
            else:
                time.sleep(sleep_for)
