import re
from datetime import timezone

from flask import Blueprint, g, jsonify, make_response, request
from psycopg2.errors import LockNotAvailable, QueryCanceled
from pydantic import ValidationError
from sqlalchemy import text
from sqlalchemy.exc import OperationalError

from constants import SO_PICKED, SO_PACKED, SO_SHIPPED
from middleware.auth_middleware import require_wms_token
from middleware.db import with_db
from schemas.dockd import ShipBody, VoidShipBody
from services.dockd_service import canonical_body_sha256, get_max_body_kb
from services.events_service import get_user_external_id
from services.rate_limit import limiter
from services.shipping_service import (
    record_ship,
    record_void_ship,
    require_packing_before_shipping,
)


dockd_bp = Blueprint("dockd", __name__)


_SO_NUMBER_RE = re.compile(r"^[A-Za-z0-9_\-#.]+$")
_SO_NUMBER_MAX_LEN = 128


def _draft_response(body, status_code=200, extra_headers=None):
    response = make_response(jsonify(body), status_code)
    response.headers["X-SEA-Canonical-Model"] = "DRAFT-v1"
    if extra_headers:
        for k, v in extra_headers.items():
            response.headers[k] = v
    return response


def _err(error_kind, message, status_code, details=None):
    return _draft_response(
        {
            "error_kind": error_kind,
            "message": message,
            "details": details or {},
        },
        status_code,
    )


def _validate_so_number(so_number):
    if not so_number or len(so_number) > _SO_NUMBER_MAX_LEN:
        return _err("invalid_so_number", "so_number length out of range", 422)
    if not _SO_NUMBER_RE.match(so_number):
        return _err("invalid_so_number", "so_number contains disallowed characters", 422)
    return None


@dockd_bp.route("/orders/<so_number>", methods=["GET"])
@require_wms_token
@limiter.limit("60 per minute")
@with_db
def get_order(so_number):
    err = _validate_so_number(so_number)
    if err is not None:
        return err

    token_warehouse_ids = list(g.current_token.get("warehouse_ids") or [])
    if not token_warehouse_ids:
        return _err("not_found", "order not found", 404)

    so = g.db.execute(
        text(
            """
            SELECT so_id, so_number, external_id, status, warehouse_id,
                   customer_name, customer_phone, ship_method, memo,
                   shipping_address_name, shipping_address_line1,
                   shipping_address_line2, shipping_address_city,
                   shipping_address_state, shipping_address_postal_code,
                   shipping_address_country, shipping_address_phone,
                   order_total, customer_shipping_paid, created_by,
                   order_date, created_at, shipped_at, carrier,
                   tracking_number
              FROM sales_orders
             WHERE so_number = :so_number
               AND warehouse_id = ANY(:wh_ids)
             LIMIT 1
            """
        ),
        {"so_number": so_number, "wh_ids": token_warehouse_ids},
    ).fetchone()

    if not so:
        return _err("not_found", "order not found", 404)

    items = g.db.execute(
        text(
            """
            SELECT i.external_id AS item_external_id, i.sku, i.item_name,
                   sol.quantity_picked AS qty,
                   sol.quantity_ordered AS qty_ordered
              FROM sales_order_lines sol
              JOIN items i ON i.item_id = sol.item_id
             WHERE sol.so_id = :so_id
             ORDER BY sol.line_number
            """
        ),
        {"so_id": so.so_id},
    ).fetchall()

    packing_required = require_packing_before_shipping(g.db)
    shippable_from_statuses = (
        [SO_PACKED] if packing_required else [SO_PICKED, SO_PACKED]
    )
    shippable = so.status in shippable_from_statuses

    shipped_by = None
    if so.status == SO_SHIPPED:
        ff = g.db.execute(
            text(
                """
                SELECT shipped_by
                  FROM item_fulfillments
                 WHERE so_id = :so_id AND status = 'SHIPPED'
                 ORDER BY shipped_at DESC NULLS LAST
                 LIMIT 1
                """
            ),
            {"so_id": so.so_id},
        ).fetchone()
        if ff:
            shipped_by = ff.shipped_by

    body = {
        "so_number": so.so_number,
        "external_id": str(so.external_id),
        "status": so.status,
        "warehouse_id": so.warehouse_id,
        "customer_name": so.customer_name,
        "customer_phone": so.customer_phone,
        "memo": so.memo,
        "shipping_address": {
            "name": so.shipping_address_name,
            "line1": so.shipping_address_line1,
            "line2": so.shipping_address_line2,
            "city": so.shipping_address_city,
            "state": so.shipping_address_state,
            "postal_code": so.shipping_address_postal_code,
            "country": so.shipping_address_country,
            "phone": so.shipping_address_phone,
        },
        "ship_method": so.ship_method,
        "items": [
            {
                "external_id": str(it.item_external_id),
                "sku": it.sku,
                "display_name": it.item_name,
                "qty": it.qty,
                "qty_ordered": it.qty_ordered,
            }
            for it in items
        ],
        "order_total": float(so.order_total) if so.order_total is not None else None,
        "customer_shipping_paid": (
            float(so.customer_shipping_paid)
            if so.customer_shipping_paid is not None
            else None
        ),
        "marketplace": so.created_by,
        "order_date": so.order_date.isoformat() if so.order_date else None,
        "ff_created_at": so.created_at.isoformat() if so.created_at else None,
        "shippable": shippable,
        "shippable_from_statuses": shippable_from_statuses,
        "shipped_by": shipped_by,
        "tracking_number": so.tracking_number,
        "carrier": so.carrier,
        "shipped_at": so.shipped_at.isoformat() if so.shipped_at else None,
        "station_label": None,
    }
    return _draft_response(body, 200)


_BARCODE_RE = re.compile(r"^[A-Za-z0-9_\-./]+$")
_BARCODE_MAX_LEN = 128


def _validate_barcode(barcode):
    if not barcode or len(barcode) > _BARCODE_MAX_LEN:
        return _err("invalid_barcode", "barcode length out of range", 422)
    if not _BARCODE_RE.match(barcode):
        return _err(
            "invalid_barcode",
            "barcode contains disallowed characters",
            422,
        )
    return None


@dockd_bp.route("/items/<barcode>", methods=["GET"])
@require_wms_token
@limiter.limit("60 per minute")
@with_db
def get_item(barcode):
    barcode = (barcode or "").strip()
    err = _validate_barcode(barcode)
    if err is not None:
        return err

    item_row = g.db.execute(
        text(
            """
            SELECT item_id, sku, item_name, category, weight_lbs
            FROM items
            WHERE sku = :barcode
               OR barcode_aliases @> CAST(:barcode_json AS jsonb)
            LIMIT 1
            """
        ),
        {"barcode": barcode, "barcode_json": f'["{barcode}"]'},
    ).fetchone()

    if not item_row:
        return _err("not_found", f"item '{barcode}' not found", 404)

    location_rows = g.db.execute(
        text(
            """
            SELECT i.bin_id, b.bin_code, b.bin_type, z.zone_name,
                   i.quantity_on_hand, i.quantity_allocated,
                   (i.quantity_on_hand - i.quantity_allocated) AS quantity_available,
                   i.lot_number, i.warehouse_id
            FROM inventory i
            JOIN bins b ON b.bin_id = i.bin_id
            LEFT JOIN zones z ON z.zone_id = b.zone_id
            WHERE i.item_id = :item_id
            """
        ),
        {"item_id": item_row.item_id},
    ).fetchall()

    allowed_wids = set(g.current_token.get("warehouse_ids") or [])
    if allowed_wids:
        location_rows = [
            r for r in location_rows if r.warehouse_id in allowed_wids
        ]
    else:
        location_rows = []

    return _draft_response({
        "item": {
            "item_id": item_row.item_id,
            "sku": item_row.sku,
            "item_name": item_row.item_name,
            "category": item_row.category,
            "weight_lbs": (
                float(item_row.weight_lbs) if item_row.weight_lbs else None
            ),
        },
        "locations": [
            {
                "bin_id": r.bin_id,
                "bin_code": r.bin_code,
                "bin_type": r.bin_type,
                "zone_name": r.zone_name,
                "quantity_on_hand": r.quantity_on_hand,
                "quantity_allocated": r.quantity_allocated,
                "quantity_available": r.quantity_available,
                "lot_number": r.lot_number,
            }
            for r in location_rows
        ],
    }, 200)


_SHIP_ENDPOINT = "ship"


def _replay_response(cached_row, headers=None):
    extra = {"X-Idempotent-Replay": "true"}
    if headers:
        extra.update(headers)
    return _draft_response(
        cached_row.response_body,
        cached_row.response_status,
        extra_headers=extra,
    )


@dockd_bp.route("/orders/<so_number>/ship", methods=["POST"])
@require_wms_token
@limiter.limit("30 per minute", exempt_when=lambda: getattr(g, "_dockd_replay_hit", False))
@with_db
def ship_order(so_number):
    err = _validate_so_number(so_number)
    if err is not None:
        return err

    cap_bytes = get_max_body_kb() * 1024
    if request.content_length is not None and request.content_length > cap_bytes:
        return _err(
            "body_too_large",
            "request body exceeds SEA_DOCKD_MAX_BODY_KB",
            413,
            {"max_body_kb": get_max_body_kb()},
        )

    try:
        body = ShipBody.model_validate(request.get_json(silent=False))
    except ValidationError as exc:
        first = exc.errors()[0]
        field = ".".join(str(p) for p in first.get("loc", ()))
        return _err(
            "invalid_body",
            "body failed schema validation",
            422,
            {"field": field, "reason": first.get("type", "value_error")},
        )
    except Exception:
        return _err("invalid_body", "body is not valid JSON", 422)

    body_dict = body.model_dump(mode="json")
    body_hash = canonical_body_sha256(body_dict)
    idempotency_key_str = body_dict["idempotency_key"]

    token_id = g.current_token["token_id"]
    token_warehouse_ids = list(g.current_token.get("warehouse_ids") or [])

    cached = g.db.execute(
        text(
            """
            SELECT endpoint, request_body_sha256, response_body, response_status,
                   so_number AS cached_so_number
              FROM dockd_idempotency
             WHERE token_id = :token_id AND idempotency_key = :key
             LIMIT 1
            """
        ),
        {"token_id": token_id, "key": idempotency_key_str},
    ).fetchone()
    if cached is not None:
        if cached.endpoint != _SHIP_ENDPOINT or cached.request_body_sha256 != body_hash:
            return _err(
                "idempotency_key_reused_with_different_body",
                "idempotency_key was previously used with a different body or endpoint",
                409,
            )
        if cached.response_body is None:
            pass
        else:
            g._dockd_replay_hit = True
            return _replay_response(cached)

    operator_external_id = get_user_external_id(g.db, body.operator_username)
    if operator_external_id is None:
        return _err(
            "unknown_operator",
            "operator_username does not resolve to a SEA users row",
            422,
            {"field": "operator_username"},
        )

    station_label = g.current_token.get("token_name")

    try:
        g.db.execute(text("SET LOCAL lock_timeout = '5s'"))
    except OperationalError:
        pass

    try:
        sentinel = g.db.execute(
            text(
                """
                INSERT INTO dockd_idempotency
                    (token_id, idempotency_key, endpoint, so_number,
                     request_body_sha256, response_body, response_status, created_at)
                VALUES (:token_id, :key, :endpoint, :so_number,
                        :body_hash, NULL, NULL, NOW())
                ON CONFLICT (token_id, idempotency_key) DO NOTHING
                RETURNING token_id
                """
            ),
            {
                "token_id": token_id,
                "key": idempotency_key_str,
                "endpoint": _SHIP_ENDPOINT,
                "so_number": so_number,
                "body_hash": body_hash,
            },
        ).fetchone()
    except OperationalError as exc:
        if isinstance(exc.orig, (LockNotAvailable, QueryCanceled)):
            g.db.rollback()
            return _err(
                "idempotency_lock_timeout",
                "concurrent ship in flight; retry with the same key",
                503,
            )
        raise

    if sentinel is None:
        peer = g.db.execute(
            text(
                """
                SELECT endpoint, request_body_sha256, response_body, response_status
                  FROM dockd_idempotency
                 WHERE token_id = :token_id AND idempotency_key = :key
                """
            ),
            {"token_id": token_id, "key": idempotency_key_str},
        ).fetchone()
        g.db.commit()
        if peer is None:
            return _err(
                "idempotency_lock_timeout",
                "could not claim idempotency sentinel; retry",
                503,
            )
        if peer.endpoint != _SHIP_ENDPOINT or peer.request_body_sha256 != body_hash:
            return _err(
                "idempotency_key_reused_with_different_body",
                "idempotency_key was previously used with a different body or endpoint",
                409,
            )
        g._dockd_replay_hit = True
        return _replay_response(peer)

    if not token_warehouse_ids:
        g.db.rollback()
        return _err("not_found", "order not found", 404)

    so = g.db.execute(
        text(
            """
            SELECT so_id, so_number, external_id, status, warehouse_id,
                   tracking_number, carrier, shipped_at
              FROM sales_orders
             WHERE so_number = :so_number
               AND warehouse_id = ANY(:wh_ids)
             FOR UPDATE
            """
        ),
        {"so_number": so_number, "wh_ids": token_warehouse_ids},
    ).fetchone()

    if so is None:
        g.db.rollback()
        return _err("not_found", "order not found", 404)

    if so.status == SO_SHIPPED:
        ff = g.db.execute(
            text(
                """
                SELECT shipped_by FROM item_fulfillments
                 WHERE so_id = :so_id AND status = 'SHIPPED'
                 ORDER BY shipped_at DESC NULLS LAST LIMIT 1
                """
            ),
            {"so_id": so.so_id},
        ).fetchone()
        existing_shipped_by = ff.shipped_by if ff else None
        g.db.rollback()
        return _err(
            "already_shipped",
            "order has already been shipped",
            409,
            {
                "existing_tracking": so.tracking_number,
                "carrier": so.carrier,
                "shipped_at": so.shipped_at.isoformat() if so.shipped_at else None,
                "shipped_by": existing_shipped_by,
                "station_label": None,
            },
        )

    packing_required = require_packing_before_shipping(g.db)
    allowed_statuses = (
        [SO_PACKED] if packing_required else [SO_PICKED, SO_PACKED]
    )
    if so.status not in allowed_statuses:
        g.db.rollback()
        return _err(
            "not_in_shippable_status",
            "order is not in a shippable status",
            410,
            {
                "current_status": so.status,
                "allowed_statuses": allowed_statuses,
            },
        )

    audit_extra = {
        "station_label": station_label,
        "manual_link": body.manual_link,
        "idempotency_key": idempotency_key_str,
        "operator_username": body.operator_username,
    }
    if body.weight is not None:
        audit_extra["weight"] = float(body.weight)
    if body.dims is not None:
        audit_extra["dims"] = {
            "l": float(body.dims.l), "w": float(body.dims.w), "h": float(body.dims.h),
        }

    try:
        result = record_ship(
            g.db,
            so_id=so.so_id,
            so_number=so.so_number,
            so_external_id=so.external_id,
            warehouse_id=so.warehouse_id,
            tracking_number=body.tracking,
            carrier=body.carrier,
            ship_method=body.ship_method,
            username=body.operator_username,
            source_txn_id=idempotency_key_str,
            pre_ship_status=so.status,
            shipping_cost=body.shipping_cost,
            audit_details_extra=audit_extra,
        )
    except ValueError as e:
        g.db.rollback()
        return _err("line_under_picked", str(e), 400)

    response_body_dict = {
        "status": SO_SHIPPED,
        "tracking": body.tracking,
        "shipped_at": result["shipped_at"].astimezone(timezone.utc).isoformat().replace("+00:00", "Z"),
        "fulfillment_id": result["fulfillment_id"],
        "audit_log_id": result["audit_log_id"],
    }

    import json as _json
    g.db.execute(
        text(
            """
            UPDATE dockd_idempotency
               SET response_body = CAST(:body AS jsonb),
                   response_status = :status
             WHERE token_id = :token_id AND idempotency_key = :key
            """
        ),
        {
            "token_id": token_id,
            "key": idempotency_key_str,
            "body": _json.dumps(response_body_dict),
            "status": 200,
        },
    )

    g.db.commit()

    return _draft_response(response_body_dict, 200)


_VOID_ENDPOINT = "void-ship"


@dockd_bp.route("/orders/<so_number>/void-ship", methods=["POST"])
@require_wms_token
@limiter.limit("10 per minute", exempt_when=lambda: getattr(g, "_dockd_replay_hit", False))
@with_db
def void_ship(so_number):
    err = _validate_so_number(so_number)
    if err is not None:
        return err

    cap_bytes = get_max_body_kb() * 1024
    if request.content_length is not None and request.content_length > cap_bytes:
        return _err(
            "body_too_large",
            "request body exceeds SEA_DOCKD_MAX_BODY_KB",
            413,
            {"max_body_kb": get_max_body_kb()},
        )

    try:
        body = VoidShipBody.model_validate(request.get_json(silent=False))
    except ValidationError as exc:
        first = exc.errors()[0]
        field = ".".join(str(p) for p in first.get("loc", ()))
        return _err(
            "invalid_body",
            "body failed schema validation",
            422,
            {"field": field, "reason": first.get("type", "value_error")},
        )
    except Exception:
        return _err("invalid_body", "body is not valid JSON", 422)

    body_dict = body.model_dump(mode="json")
    body_hash = canonical_body_sha256(body_dict)
    idempotency_key_str = body_dict["idempotency_key"]

    token_id = g.current_token["token_id"]
    token_warehouse_ids = list(g.current_token.get("warehouse_ids") or [])

    cached = g.db.execute(
        text(
            """
            SELECT endpoint, request_body_sha256, response_body, response_status
              FROM dockd_idempotency
             WHERE token_id = :token_id AND idempotency_key = :key
             LIMIT 1
            """
        ),
        {"token_id": token_id, "key": idempotency_key_str},
    ).fetchone()
    if cached is not None:
        if cached.endpoint != _VOID_ENDPOINT or cached.request_body_sha256 != body_hash:
            return _err(
                "idempotency_key_reused_with_different_body",
                "idempotency_key was previously used with a different body or endpoint",
                409,
            )
        if cached.response_body is not None:
            g._dockd_replay_hit = True
            return _replay_response(cached)

    operator_external_id = get_user_external_id(g.db, body.operator_username)
    if operator_external_id is None:
        return _err(
            "unknown_operator",
            "operator_username does not resolve to a SEA users row",
            422,
            {"field": "operator_username"},
        )

    station_label = g.current_token.get("token_name")

    try:
        g.db.execute(text("SET LOCAL lock_timeout = '5s'"))
    except OperationalError:
        pass

    try:
        sentinel = g.db.execute(
            text(
                """
                INSERT INTO dockd_idempotency
                    (token_id, idempotency_key, endpoint, so_number,
                     request_body_sha256, response_body, response_status, created_at)
                VALUES (:token_id, :key, :endpoint, :so_number,
                        :body_hash, NULL, NULL, NOW())
                ON CONFLICT (token_id, idempotency_key) DO NOTHING
                RETURNING token_id
                """
            ),
            {
                "token_id": token_id,
                "key": idempotency_key_str,
                "endpoint": _VOID_ENDPOINT,
                "so_number": so_number,
                "body_hash": body_hash,
            },
        ).fetchone()
    except OperationalError as exc:
        if isinstance(exc.orig, (LockNotAvailable, QueryCanceled)):
            g.db.rollback()
            return _err(
                "idempotency_lock_timeout",
                "concurrent void in flight; retry with the same key",
                503,
            )
        raise

    if sentinel is None:
        peer = g.db.execute(
            text(
                """
                SELECT endpoint, request_body_sha256, response_body, response_status
                  FROM dockd_idempotency
                 WHERE token_id = :token_id AND idempotency_key = :key
                """
            ),
            {"token_id": token_id, "key": idempotency_key_str},
        ).fetchone()
        g.db.commit()
        if peer is None:
            return _err(
                "idempotency_lock_timeout",
                "could not claim idempotency sentinel; retry",
                503,
            )
        if peer.endpoint != _VOID_ENDPOINT or peer.request_body_sha256 != body_hash:
            return _err(
                "idempotency_key_reused_with_different_body",
                "idempotency_key was previously used with a different body or endpoint",
                409,
            )
        g._dockd_replay_hit = True
        return _replay_response(peer)

    if not token_warehouse_ids:
        g.db.rollback()
        return _err("not_found", "order not found", 404)

    so = g.db.execute(
        text(
            """
            SELECT so_id, so_number, external_id, status, warehouse_id
              FROM sales_orders
             WHERE so_number = :so_number
               AND warehouse_id = ANY(:wh_ids)
             FOR UPDATE
            """
        ),
        {"so_number": so_number, "wh_ids": token_warehouse_ids},
    ).fetchone()

    if so is None:
        g.db.rollback()
        return _err("not_found", "order not found", 404)

    if so.status != SO_SHIPPED:
        g.db.rollback()
        return _err(
            "not_shipped",
            "order is not in SHIPPED status; cannot void",
            409,
            {"current_status": so.status},
        )

    ff = g.db.execute(
        text(
            """
            SELECT fulfillment_id, pre_ship_status
              FROM item_fulfillments
             WHERE so_id = :so_id AND status = 'SHIPPED'
             ORDER BY shipped_at DESC NULLS LAST, fulfillment_id DESC
             LIMIT 1
            """
        ),
        {"so_id": so.so_id},
    ).fetchone()

    if ff is None:
        g.db.rollback()
        return _err(
            "not_shipped",
            "no SHIPPED fulfillment found for this order",
            409,
            {"current_status": so.status},
        )

    audit_extra = {
        "station_label": station_label,
        "idempotency_key": idempotency_key_str,
        "operator_username": body.operator_username,
    }

    result = record_void_ship(
        g.db,
        so_id=so.so_id,
        so_number=so.so_number,
        so_external_id=so.external_id,
        warehouse_id=so.warehouse_id,
        fulfillment_id=ff.fulfillment_id,
        pre_ship_status=ff.pre_ship_status,
        operator_username=body.operator_username,
        operator_external_id=operator_external_id,
        reason=body.reason,
        source_txn_id=idempotency_key_str,
        audit_details_extra=audit_extra,
    )

    response_body_dict = {
        "status": result["reverted_to_status"],
        "voided_at": result["voided_at"].astimezone(timezone.utc).isoformat().replace("+00:00", "Z"),
        "audit_log_id": result["audit_log_id"],
    }

    import json as _json
    g.db.execute(
        text(
            """
            UPDATE dockd_idempotency
               SET response_body = CAST(:body AS jsonb),
                   response_status = :status
             WHERE token_id = :token_id AND idempotency_key = :key
            """
        ),
        {
            "token_id": token_id,
            "key": idempotency_key_str,
            "body": _json.dumps(response_body_dict),
            "status": 200,
        },
    )

    g.db.commit()

    return _draft_response(response_body_dict, 200)
