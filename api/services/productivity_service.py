from __future__ import annotations

import threading
import time
from datetime import date
from typing import Dict, List, Optional, Tuple

from sqlalchemy import text


_CACHE_TTL_SECONDS = 60.0
_cache_lock = threading.Lock()
_cache: Dict[Tuple[int, str, str], Tuple[float, dict]] = {}


DASHBOARD_EVENTS: List[Tuple[str, str, str]] = [
    ("picking",       "PICK",    "orders"),
    ("packing",       "PACK",    "units"),
    ("shipped",       "SHIP",    "orders"),
    ("received_skus", "RECEIVE", "unique_skus"),
    ("putaway_skus",  "PUTAWAY", "unique_skus"),
]

EVENT_LABELS = {
    "picking":       "Picking (orders)",
    "packing":       "Packing (units)",
    "shipped":       "Shipped (orders)",
    "received_skus": "Received (unique SKUs)",
    "putaway_skus":  "Put Away (unique SKUs)",
}


def _agg_picking(db, warehouse_id, start, end):
    rows = db.execute(
        text(
            """
            SELECT user_id, COUNT(DISTINCT entity_id) AS v
              FROM audit_log
             WHERE action_type = 'PICK'
               AND entity_type = 'SO'
               AND created_at >= :start AND created_at < :end
               AND warehouse_id = :wid
             GROUP BY user_id
            """
        ),
        {"start": start, "end": end, "wid": warehouse_id},
    ).fetchall()
    return [(r.user_id, int(r.v)) for r in rows]


def _agg_packing(db, warehouse_id, start, end):
    rows = db.execute(
        text(
            """
            SELECT user_id, COALESCE(SUM((details->>'total_items')::int), 0) AS v
              FROM audit_log
             WHERE action_type = 'PACK'
               AND created_at >= :start AND created_at < :end
               AND warehouse_id = :wid
               AND details ? 'total_items'
             GROUP BY user_id
            """
        ),
        {"start": start, "end": end, "wid": warehouse_id},
    ).fetchall()
    return [(r.user_id, int(r.v)) for r in rows]


def _agg_shipped(db, warehouse_id, start, end):
    rows = db.execute(
        text(
            """
            SELECT user_id, COUNT(*) AS v
              FROM audit_log
             WHERE action_type = 'SHIP'
               AND created_at >= :start AND created_at < :end
               AND warehouse_id = :wid
             GROUP BY user_id
            """
        ),
        {"start": start, "end": end, "wid": warehouse_id},
    ).fetchall()
    return [(r.user_id, int(r.v)) for r in rows]


def _agg_received_skus(db, warehouse_id, start, end):
    rows = db.execute(
        text(
            """
            SELECT user_id, COUNT(DISTINCT details->>'item_id') AS v
              FROM audit_log
             WHERE action_type = 'RECEIVE'
               AND created_at >= :start AND created_at < :end
               AND warehouse_id = :wid
               AND details ? 'item_id'
             GROUP BY user_id
            """
        ),
        {"start": start, "end": end, "wid": warehouse_id},
    ).fetchall()
    return [(r.user_id, int(r.v)) for r in rows]


def _agg_putaway_skus(db, warehouse_id, start, end):
    rows = db.execute(
        text(
            """
            SELECT user_id, COUNT(DISTINCT entity_id) AS v
              FROM audit_log
             WHERE action_type = 'PUTAWAY'
               AND created_at >= :start AND created_at < :end
               AND warehouse_id = :wid
               AND entity_type = 'ITEM'
             GROUP BY user_id
            """
        ),
        {"start": start, "end": end, "wid": warehouse_id},
    ).fetchall()
    return [(r.user_id, int(r.v)) for r in rows]


_AGGREGATORS = {
    "picking":       _agg_picking,
    "packing":       _agg_packing,
    "shipped":       _agg_shipped,
    "received_skus": _agg_received_skus,
    "putaway_skus":  _agg_putaway_skus,
}


def _is_packing_required(db) -> bool:
    row = db.execute(
        text(
            "SELECT value FROM app_settings "
            " WHERE key = 'require_packing_before_shipping'"
        )
    ).fetchone()
    if row is None:
        return True
    return str(row.value).lower() != "false"


def get_productivity(
    db,
    warehouse_id: int,
    start,
    end,
    *,
    skip_cache: bool = False,
) -> dict:
    cache_key = (
        warehouse_id,
        start.isoformat() if hasattr(start, "isoformat") else str(start),
        end.isoformat() if hasattr(end, "isoformat") else str(end),
    )
    now = time.monotonic()
    if not skip_cache:
        with _cache_lock:
            cached = _cache.get(cache_key)
            if cached and (now - cached[0]) < _CACHE_TTL_SECONDS:
                return cached[1]

    show_packing = _is_packing_required(db)
    visible = [
        (slug, action, kind)
        for (slug, action, kind) in DASHBOARD_EVENTS
        if slug != "packing" or show_packing
    ]
    visible_slugs = [slug for (slug, _, _) in visible]

    users: Dict[str, Dict[str, int]] = {}
    totals_per_event: Dict[str, int] = {slug: 0 for slug in visible_slugs}
    for slug, _action, _kind in visible:
        for user_id, value in _AGGREGATORS[slug](db, warehouse_id, start, end):
            users.setdefault(user_id, {})[slug] = value
            totals_per_event[slug] += value

    serialised_users = []
    for user_id, metrics in users.items():
        full_metrics = {slug: int(metrics.get(slug, 0)) for slug in visible_slugs}
        serialised_users.append({
            "user_id": user_id,
            "username": user_id,
            "display_name": user_id,
            "metrics": full_metrics,
            "total": sum(full_metrics.values()),
        })
    serialised_users.sort(key=lambda u: (-u["total"], u["user_id"]))

    payload = {
        "range": {
            "start": cache_key[1],
            "end": cache_key[2],
        },
        "warehouse_id": warehouse_id,
        "events_visible": visible_slugs,
        "users": serialised_users,
        "totals_per_event": totals_per_event,
    }

    with _cache_lock:
        _cache[cache_key] = (now, payload)
    return payload


def clear_cache() -> None:
    with _cache_lock:
        _cache.clear()
