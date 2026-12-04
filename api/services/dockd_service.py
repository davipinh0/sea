import hashlib
import json
import os
from typing import Any, Mapping


SEA_DOCKD_MAX_BODY_KB_DEFAULT = 64
SEA_DOCKD_MAX_BODY_KB_FLOOR = 16
SEA_DOCKD_MAX_BODY_KB_CEILING = 1024


def get_max_body_kb() -> int:
    return int(os.getenv("SEA_DOCKD_MAX_BODY_KB", str(SEA_DOCKD_MAX_BODY_KB_DEFAULT)))


def canonical_body_sha256(body_dict: Mapping[str, Any]) -> str:
    payload = {k: v for k, v in body_dict.items() if k != "idempotency_key"}
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()
