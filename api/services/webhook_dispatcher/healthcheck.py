import os
import sys
import time
from typing import Optional

from . import HEARTBEAT_FILE_DEFAULT


STALENESS_THRESHOLD_S = 30


def is_healthy(
    heartbeat_file: Optional[str] = None,
    threshold_s: int = STALENESS_THRESHOLD_S,
    now_fn=time.time,
) -> bool:
    path = heartbeat_file or os.environ.get(
        "DISPATCHER_HEARTBEAT_FILE", HEARTBEAT_FILE_DEFAULT
    )
    try:
        mtime = os.path.getmtime(path)
    except OSError:
        return False
    return (now_fn() - mtime) <= threshold_s


def main() -> int:
    return 0 if is_healthy() else 1


if __name__ == "__main__":
    sys.exit(main())
