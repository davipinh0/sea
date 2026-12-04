import os
import sys
import time

from . import HEARTBEAT_FILE_DEFAULT

STALENESS_THRESHOLD_S = 30


def is_healthy(heartbeat_file=None, threshold_s=STALENESS_THRESHOLD_S, now_fn=time.time):
    path = heartbeat_file or os.environ.get(
        "CONNECTOR_PUBLISHER_HEARTBEAT_FILE", HEARTBEAT_FILE_DEFAULT
    )
    try:
        mtime = os.path.getmtime(path)
    except OSError:
        return False
    return (now_fn() - mtime) <= threshold_s


def main():
    sys.exit(0 if is_healthy() else 1)


if __name__ == "__main__":
    main()
