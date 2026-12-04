import json
import time
from typing import Dict, List, Optional

from flask import Blueprint, Response, g, jsonify, request
from sqlalchemy import text

from middleware.auth_middleware import require_wms_token
from middleware.db import with_db
from schemas.polling import AckBody, PollQuery
from services import events_schema_registry
from services.rate_limit import limiter
from utils.validation import validate_body


polling_bp = Blueprint("polling", __name__)


_HEARTBEAT_THROTTLE_SECONDS = 30
_last_heartbeat_write: Dict[str, float] = {}


def _scope_violation(request_values, allowed_values) -> bool:
    if not request_values:
        return False
    allowed = set(allowed_values or [])
    return any(v not in allowed for v in request_values)


def _parse_types_csv(raw: Optional[str]) -> List[str]:
    if not raw:
        return []
    return [t.strip() for t in raw.split(",") if t.strip()]


def _build_events_query(
    after: int,
    allowed_warehouses: List[int],
    allowed_event_types: List[str],
    request_warehouse_id: Optional[int],
    request_types: List[str],
    subscription_warehouse_ids: Optional[List[int]],
    subscription_event_types: Optional[List[str]],
    limit: int,
):
    clauses = [
        "event_id > :after",
        "visible_at IS NOT NULL",
        "visible_at <= NOW() - INTERVAL '2 seconds'",
        "warehouse_id = ANY(:allowed_warehouses)",
        "event_type = ANY(:allowed_event_types)",
    ]
    params = {
        "after": after,
        "allowed_warehouses": allowed_warehouses,
        "allowed_event_types": allowed_event_types,
        "limit": limit,
    }
    if request_warehouse_id is not None:
        clauses.append("warehouse_id = :request_warehouse_id")
        params["request_warehouse_id"] = request_warehouse_id
    if request_types:
        clauses.append("event_type = ANY(:request_types)")
        params["request_types"] = request_types
    if subscription_warehouse_ids:
        clauses.append("warehouse_id = ANY(:sub_warehouse_ids)")
        params["sub_warehouse_ids"] = subscription_warehouse_ids
    if subscription_event_types:
        clauses.append("event_type = ANY(:sub_event_types)")
        params["sub_event_types"] = subscription_event_types
    sql = (
        "SELECT event_id, event_type, event_version, event_timestamp, "
        "       aggregate_type, aggregate_external_id, warehouse_id, "
        "       source_txn_id, payload "
        "  FROM integration_events "
        " WHERE " + " AND ".join(clauses) + " "
        " ORDER BY event_id ASC "
        " LIMIT :limit"
    )
    return sql, params


def _row_to_envelope(row) -> dict:
    payload = row.payload
    if isinstance(payload, str):
        payload = json.loads(payload)
    return {
        "event_id": row.event_id,
        "event_type": row.event_type,
        "event_version": row.event_version,
        "event_timestamp": row.event_timestamp.isoformat(),
        "aggregate_type": row.aggregate_type,
        "aggregate_id": str(row.aggregate_external_id),
        "warehouse_id": row.warehouse_id,
        "source_txn_id": str(row.source_txn_id),
        "data": payload,
    }


def _load_consumer_group(db, consumer_group_id: str):
    return db.execute(
        text(
            "SELECT consumer_group_id, last_cursor, subscription "
            "  FROM consumer_groups WHERE consumer_group_id = :cgid"
        ),
        {"cgid": consumer_group_id},
    ).fetchone()


def _maybe_write_heartbeat(db, consumer_group_id: str) -> bool:
    now = time.monotonic()
    last_write = _last_heartbeat_write.get(consumer_group_id, 0.0)
    if (now - last_write) < _HEARTBEAT_THROTTLE_SECONDS:
        return False
    db.execute(
        text(
            "UPDATE consumer_groups SET last_heartbeat = NOW() "
            " WHERE consumer_group_id = :cgid"
        ),
        {"cgid": consumer_group_id},
    )
    _last_heartbeat_write[consumer_group_id] = now
    return True


@polling_bp.route("/", methods=["GET"], strict_slashes=False)
@require_wms_token
@limiter.limit("120 per minute")
@with_db
def poll_events():
    try:
        query = PollQuery(
            after=request.args.get("after", type=int),
            consumer_group=request.args.get("consumer_group") or None,
            types=request.args.get("types") or None,
            warehouse_id=request.args.get("warehouse_id", type=int),
            limit=request.args.get("limit", default=500, type=int),
        )
    except Exception as e:  # noqa: BLE001 -- Pydantic validation error
        return jsonify({"error": str(e)}), 400

    token = g.current_token
    allowed_warehouses = list(token.get("warehouse_ids") or [])
    allowed_event_types = list(token.get("event_types") or [])
    request_types = _parse_types_csv(query.types)

    if query.warehouse_id is not None and _scope_violation(
        [query.warehouse_id], allowed_warehouses
    ):
        return jsonify({"error": "scope_violation", "field": "warehouse_id"}), 403
    if request_types and _scope_violation(request_types, allowed_event_types):
        return jsonify({"error": "scope_violation", "field": "types"}), 403

    subscription_warehouse_ids: Optional[List[int]] = None
    subscription_event_types: Optional[List[str]] = None
    after = query.after or 0

    if query.consumer_group is not None:
        cg_row = _load_consumer_group(g.db, query.consumer_group)
        if cg_row is None:
            return jsonify({"error": "consumer_group_not_found"}), 404
        after = cg_row.last_cursor
        subscription = cg_row.subscription or {}
        if isinstance(subscription, str):
            subscription = json.loads(subscription)
        if not isinstance(subscription, dict):
            return jsonify({"error": "subscription_invalid"}), 409
        sub_wh = subscription.get("warehouse_ids")
        sub_et = subscription.get("event_types")
        try:
            if sub_wh:
                subscription_warehouse_ids = [int(w) for w in sub_wh]
            if sub_et:
                subscription_event_types = [str(t) for t in sub_et]
        except (TypeError, ValueError):
            return jsonify({"error": "subscription_invalid"}), 409

    sql, params = _build_events_query(
        after=after,
        allowed_warehouses=allowed_warehouses,
        allowed_event_types=allowed_event_types,
        request_warehouse_id=query.warehouse_id,
        request_types=request_types,
        subscription_warehouse_ids=subscription_warehouse_ids,
        subscription_event_types=subscription_event_types,
        limit=query.limit,
    )
    rows = g.db.execute(text(sql), params).fetchall()
    events = [_row_to_envelope(r) for r in rows]
    next_cursor = events[-1]["event_id"] if events else after

    if query.consumer_group is not None:
        _maybe_write_heartbeat(g.db, query.consumer_group)
        g.db.commit()

    return jsonify({"events": events, "next_cursor": next_cursor})


@polling_bp.route("/ack", methods=["POST"])
@require_wms_token
@limiter.limit("120 per minute")
@validate_body(AckBody)
@with_db
def ack_cursor(validated: AckBody):
    cg_row = g.db.execute(
        text(
            "SELECT consumer_group_id, connector_id, last_cursor "
            "  FROM consumer_groups WHERE consumer_group_id = :cgid"
        ),
        {"cgid": validated.consumer_group},
    ).fetchone()
    if cg_row is None:
        return jsonify({"error": "consumer_group_not_found"}), 404

    token_connector = g.current_token.get("connector_id")
    if token_connector and token_connector != cg_row.connector_id:
        return jsonify({"error": "consumer_group_scope_violation"}), 403

    if validated.cursor > cg_row.last_cursor:
        horizon = g.db.execute(
            text(
                "SELECT COALESCE(MAX(event_id), 0) AS max_id "
                "  FROM integration_events"
            )
        ).scalar()
        if validated.cursor > horizon:
            return jsonify({"error": "cursor_beyond_horizon"}), 400

        allowed_warehouses = list(g.current_token.get("warehouse_ids") or [])
        allowed_event_types = list(g.current_token.get("event_types") or [])
        out_of_scope = g.db.execute(
            text(
                """
                SELECT EXISTS (
                    SELECT 1 FROM integration_events
                     WHERE event_id > :last_cursor
                       AND event_id <= :cursor
                       AND NOT (
                             warehouse_id = ANY(:allowed_warehouses)
                         AND event_type  = ANY(:allowed_event_types)
                       )
                )
                """
            ),
            {
                "last_cursor": cg_row.last_cursor,
                "cursor": validated.cursor,
                "allowed_warehouses": allowed_warehouses,
                "allowed_event_types": allowed_event_types,
            },
        ).scalar()
        if out_of_scope:
            return jsonify({"error": "ack_scope_violation"}), 403

    g.db.execute(
        text(
            "UPDATE consumer_groups SET last_cursor = :cursor, updated_at = NOW() "
            " WHERE consumer_group_id = :cgid AND last_cursor <= :cursor"
        ),
        {"cgid": validated.consumer_group, "cursor": validated.cursor},
    )
    refreshed = g.db.execute(
        text(
            "SELECT last_cursor FROM consumer_groups WHERE consumer_group_id = :cgid"
        ),
        {"cgid": validated.consumer_group},
    ).fetchone()
    g.db.commit()
    return jsonify(
        {
            "consumer_group": validated.consumer_group,
            "last_cursor": refreshed.last_cursor,
        }
    )


@polling_bp.route("/types", methods=["GET"])
@require_wms_token
@limiter.limit("120 per minute")
def list_event_types():
    allowed = list(g.current_token.get("event_types") or [])
    return jsonify(
        {"types": events_schema_registry.known_types(event_types_filter=allowed)}
    )


@polling_bp.route("/schema/<event_type>/<int:version>", methods=["GET"])
@require_wms_token
@limiter.limit("120 per minute")
def serve_schema(event_type, version):
    if not any(
        e == event_type and v == version
        for e, v, _ in events_schema_registry.V150_CATALOG
    ):
        return jsonify({"error": "unknown_event_type_or_version"}), 404
    path = events_schema_registry.schema_path(event_type, version)
    with open(path, "rb") as f:
        body = f.read()
    return Response(body, mimetype="application/schema+json")
