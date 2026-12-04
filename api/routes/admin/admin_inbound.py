from flask import jsonify, request, g

from middleware.auth_middleware import require_admin_or_page_permission, require_auth
from middleware.db import with_db
from routes.admin import admin_bp
from sqlalchemy import text


_INBOUND_TABLES = {
    "sales_orders": "inbound_sales_orders",
    "items": "inbound_items",
    "customers": "inbound_customers",
    "vendors": "inbound_vendors",
    "purchase_orders": "inbound_purchase_orders",
}


_VALID_STATUSES = {"applied", "superseded"}


def _activity_union_sql(filter_resource: str | None) -> str:
    if filter_resource and filter_resource in _INBOUND_TABLES:
        table = _INBOUND_TABLES[filter_resource]
        return (
            f"SELECT '{filter_resource}' AS resource, inbound_id, source_system, "
            f"       external_id, external_version, canonical_id, "
            f"       received_at, status, superseded_at, "
            f"       ingested_via_token_id "
            f"  FROM {table} "
        )
    branches = []
    for resource, table in _INBOUND_TABLES.items():
        branches.append(
            f"SELECT '{resource}' AS resource, inbound_id, source_system, "
            f"       external_id, external_version, canonical_id, "
            f"       received_at, status, superseded_at, "
            f"       ingested_via_token_id "
            f"  FROM {table}"
        )
    return " UNION ALL ".join(branches)


@admin_bp.route("/inbound/activity", methods=["GET"])
@require_auth
@require_admin_or_page_permission("inbound")
@with_db
def list_inbound_activity():
    source_system = request.args.get("source_system")
    resource = request.args.get("resource")
    status = request.args.get("status")
    since = request.args.get("since")
    until = request.args.get("until")
    try:
        limit = int(request.args.get("limit", "100"))
    except ValueError:
        limit = 100
    limit = max(1, min(500, limit))

    if resource is not None and resource not in _INBOUND_TABLES:
        return (
            jsonify({
                "error": "unknown_resource",
                "valid": sorted(_INBOUND_TABLES.keys()),
            }),
            400,
        )
    if status is not None and status not in _VALID_STATUSES:
        return (
            jsonify({
                "error": "unknown_status",
                "valid": sorted(_VALID_STATUSES),
            }),
            400,
        )

    union_sql = _activity_union_sql(resource)
    where = []
    params = {"limit": limit}
    if source_system:
        where.append("source_system = :ss")
        params["ss"] = source_system
    if status:
        where.append("status = :st")
        params["st"] = status
    if since:
        where.append("received_at >= :since")
        params["since"] = since
    if until:
        where.append("received_at <= :until")
        params["until"] = until
    where_clause = (" WHERE " + " AND ".join(where)) if where else ""
    sql = (
        f"SELECT resource, inbound_id, source_system, external_id, "
        f"       external_version, canonical_id, received_at, status, "
        f"       superseded_at, ingested_via_token_id "
        f"  FROM ({union_sql}) AS u {where_clause} "
        f" ORDER BY received_at DESC LIMIT :limit"
    )
    rows = g.db.execute(text(sql), params).fetchall()
    return jsonify({
        "rows": [
            {
                "resource": r.resource,
                "inbound_id": r.inbound_id,
                "source_system": r.source_system,
                "external_id": r.external_id,
                "external_version": r.external_version,
                "canonical_id": str(r.canonical_id) if r.canonical_id else None,
                "received_at": r.received_at.isoformat() if r.received_at else None,
                "status": r.status,
                "superseded_at": (
                    r.superseded_at.isoformat() if r.superseded_at else None
                ),
                "ingested_via_token_id": r.ingested_via_token_id,
            }
            for r in rows
        ],
        "limit": limit,
    })


@admin_bp.route(
    "/inbound/activity/<resource>/<int:inbound_id>", methods=["GET"]
)
@require_auth
@require_admin_or_page_permission("inbound")
@with_db
def get_inbound_row(resource: str, inbound_id: int):
    if resource not in _INBOUND_TABLES:
        return (
            jsonify({
                "error": "unknown_resource",
                "valid": sorted(_INBOUND_TABLES.keys()),
            }),
            400,
        )
    table = _INBOUND_TABLES[resource]
    row = g.db.execute(
        text(
            f"SELECT inbound_id, source_system, external_id, external_version, "
            f"       canonical_id, source_payload, canonical_payload, "
            f"       received_at, status, superseded_at, ingested_via_token_id "
            f"  FROM {table} WHERE inbound_id = :iid"
        ),
        {"iid": inbound_id},
    ).fetchone()
    if row is None:
        return jsonify({"error": "not_found"}), 404
    return jsonify({
        "resource": resource,
        "inbound_id": row.inbound_id,
        "source_system": row.source_system,
        "external_id": row.external_id,
        "external_version": row.external_version,
        "canonical_id": str(row.canonical_id) if row.canonical_id else None,
        "source_payload": row.source_payload,
        "canonical_payload": row.canonical_payload,
        "received_at": row.received_at.isoformat() if row.received_at else None,
        "status": row.status,
        "superseded_at": (
            row.superseded_at.isoformat() if row.superseded_at else None
        ),
        "ingested_via_token_id": row.ingested_via_token_id,
    })
