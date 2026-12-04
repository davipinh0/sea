import json
import os
import uuid
from typing import Optional

from flask import g, has_request_context
from sqlalchemy import text

from services.events_schema_registry import get_validator

def _validation_enabled() -> bool:
    return os.getenv("SEA_VALIDATE_EVENT_SCHEMAS", "").lower() in (
        "1",
        "true",
        "yes",
    )


def emit_event(
    db,
    event_type: str,
    event_version: int,
    aggregate_type: str,
    aggregate_id: int,
    aggregate_external_id,
    warehouse_id: int,
    source_txn_id,
    payload: dict,
) -> Optional[int]:
    if _validation_enabled():
        validator = get_validator(event_type, event_version)
        validator.validate(payload)

    result = db.execute(
        text(
            """
            INSERT INTO integration_events (
                event_type, event_version, aggregate_type, aggregate_id,
                aggregate_external_id, warehouse_id, source_txn_id, payload
            )
            VALUES (
                :event_type, :event_version, :aggregate_type, :aggregate_id,
                :aggregate_external_id, :warehouse_id, :source_txn_id, CAST(:payload AS JSONB)
            )
            ON CONFLICT (aggregate_type, aggregate_id, event_type, source_txn_id) DO NOTHING
            RETURNING event_id
            """
        ),
        {
            "event_type": event_type,
            "event_version": event_version,
            "aggregate_type": aggregate_type,
            "aggregate_id": aggregate_id,
            "aggregate_external_id": _as_str(aggregate_external_id),
            "warehouse_id": warehouse_id,
            "source_txn_id": _as_str(source_txn_id),
            "payload": json.dumps(payload),
        },
    )
    row = result.fetchone()
    return row[0] if row else None


def _as_str(value):
    if isinstance(value, uuid.UUID):
        return str(value)
    return value


def resolve_source_external_id(
    db,
    source_type: str,
    canonical_id,
    source_system: Optional[str] = None,
) -> Optional[str]:
    if canonical_id is None or canonical_id == "":
        return None

    if source_system is not None:
        row = db.execute(
            text(
                """
                SELECT source_id
                FROM cross_system_mappings
                WHERE canonical_id = :cid
                  AND source_type = :stype
                  AND source_system = :ssys
                LIMIT 1
                """
            ),
            {"cid": str(canonical_id), "stype": source_type, "ssys": source_system},
        ).fetchone()
    else:
        row = db.execute(
            text(
                """
                SELECT source_id
                FROM cross_system_mappings
                WHERE canonical_id = :cid AND source_type = :stype
                ORDER BY last_updated_at DESC
                LIMIT 1
                """
            ),
            {"cid": str(canonical_id), "stype": source_type},
        ).fetchone()
    return row.source_id if row else None


def get_user_external_id(db, username: str) -> Optional[str]:
    if username is None:
        return None
    cache_attr = "_user_external_id_cache"
    cache = {}
    if has_request_context():
        cache = getattr(g, cache_attr, None)
        if cache is None:
            cache = {}
            setattr(g, cache_attr, cache)
    if username in cache:
        return cache[username]
    row = db.execute(
        text("SELECT external_id FROM users WHERE username = :u"),
        {"u": username},
    ).fetchone()
    value = str(row.external_id) if row else None
    cache[username] = value
    return value
