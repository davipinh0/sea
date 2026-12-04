import secrets
from typing import Sequence


RETRY_SCHEDULE_SECONDS: Sequence[int] = (
    1,
    4,
    15,
    60,
    5 * 60,
    30 * 60,
    2 * 3600,
    12 * 3600,
)

MAX_ATTEMPTS = 8

_JITTER_MIN = 0.9
_JITTER_MAX = 1.1

_JITTER_RNG = secrets.SystemRandom()


def retry_delay(next_attempt_number: int) -> int:
    if next_attempt_number < 2 or next_attempt_number > MAX_ATTEMPTS:
        raise ValueError(
            f"retry_delay only defined for attempt 2..{MAX_ATTEMPTS}; "
            f"got {next_attempt_number}. Attempt 1 fires at NOW() with "
            f"no delay; the 8th attempt is terminal (DLQ on failure)."
        )
    base = RETRY_SCHEDULE_SECONDS[next_attempt_number - 1]
    if base == 0:
        return 0
    jitter_factor = _JITTER_RNG.uniform(_JITTER_MIN, _JITTER_MAX)
    return max(1, int(base * jitter_factor))


def is_terminal_attempt(attempt_number: int) -> bool:
    return attempt_number >= MAX_ATTEMPTS


_RETRYABLE_4XX_STATUS = frozenset({408, 429})


def is_permanent_failure(error_kind: str, http_status) -> bool:
    if error_kind == "ssrf_rejected":
        return True
    if error_kind == "4xx":
        return http_status not in _RETRYABLE_4XX_STATUS
    return False
