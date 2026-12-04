import json
from typing import Any, Dict, Mapping


def build_envelope(event_row: Mapping[str, Any]) -> Dict[str, Any]:
    return {
        "event_id": event_row["event_id"],
        "event_type": event_row["event_type"],
        "event_version": event_row["event_version"],
        "event_timestamp": event_row["event_timestamp"],
        "aggregate_type": event_row["aggregate_type"],
        "aggregate_id": str(event_row["aggregate_external_id"]),
        "warehouse_id": event_row["warehouse_id"],
        "source_txn_id": str(event_row["source_txn_id"]),
        "data": event_row["payload"],
    }


def serialize_envelope(envelope: Mapping[str, Any]) -> bytes:
    return json.dumps(
        envelope,
        separators=(",", ":"),
        sort_keys=True,
    ).encode("utf-8")
