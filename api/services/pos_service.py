import os


SEA_POS_MAX_BODY_KB_DEFAULT = 256
SEA_POS_MAX_BODY_KB_FLOOR = 16
SEA_POS_MAX_BODY_KB_CEILING = 4096


def get_max_body_kb() -> int:
    return int(
        os.getenv("SEA_POS_MAX_BODY_KB", str(SEA_POS_MAX_BODY_KB_DEFAULT))
    )


SEA_POS_LOCK_TIMEOUT_MS_DEFAULT      = 2000
SEA_POS_STATEMENT_TIMEOUT_MS_DEFAULT = 4000
SEA_POS_TIMEOUT_MS_FLOOR             = 100
SEA_POS_TIMEOUT_MS_CEILING           = 30000


def lock_timeouts_ms() -> tuple:
    lock = int(
        os.getenv(
            "SEA_POS_LOCK_TIMEOUT_MS",
            str(SEA_POS_LOCK_TIMEOUT_MS_DEFAULT),
        )
    )
    stmt = int(
        os.getenv(
            "SEA_POS_STATEMENT_TIMEOUT_MS",
            str(SEA_POS_STATEMENT_TIMEOUT_MS_DEFAULT),
        )
    )
    return lock, stmt
