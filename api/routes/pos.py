import json
import re
import uuid as _uuid
from datetime import datetime, timezone
from decimal import Decimal

import os

from flask import Blueprint, g, jsonify, make_response, request
from psycopg2.errors import LockNotAvailable, QueryCanceled
from pydantic import ValidationError
from sqlalchemy import text
from sqlalchemy.exc import OperationalError

from constants import (
    ACTION_POS_CHECKOUT,
    ACTION_POS_REFERENCE_INGEST,
    ACTION_POS_REFUND,
    SO_WAITING_STOCK,
)
from middleware.auth_middleware import require_wms_token

def _backorder_warehouse_code():
    return os.getenv("BACKORDER_WAREHOUSE_CODE", "").strip()

from middleware.db import with_db
from schemas.pos import (
    CheckoutBody,
    ReferenceOrderBody,
    RefundBody,
    ValidateCartBody,
)
from services.audit_service import write_audit_log
from services.events_service import emit_event, get_user_external_id
from services.pos_service import get_max_body_kb, lock_timeouts_ms
from services.sales_order_service import create_rma, mint_child_so_number
from services.rate_limit import limiter
from services.dockd_service import canonical_body_sha256


pos_bp = Blueprint("pos", __name__)


_LOOKUP_RE = re.compile(r"^[A-Za-z0-9_\-#.]+$")
_LOOKUP_MAX_LEN = 64


def _draft_response(body, status_code=200, extra_headers=None):
    response = make_response(jsonify(body), status_code)
    response.headers["X-SEA-Canonical-Model"] = "DRAFT-v1"
    if extra_headers:
        for k, v in extra_headers.items():
            response.headers[k] = v
    return response


def _err(error_kind, message, status_code, details=None, extra_headers=None):
    return _draft_response(
        {
            "error_kind": error_kind,
            "message": message,
            "details": details or {},
        },
        status_code,
        extra_headers=extra_headers,
    )


def _lock_contention():
    return _err(
        "lock_contention",
        "database is busy; retry shortly",
        503,
        extra_headers={"Retry-After": "1"},
    )


def _validate_lookup_value(value, field_name):
    if not value or len(value) > _LOOKUP_MAX_LEN:
        return _err(
            "invalid_query_param",
            f"{field_name} length out of range",
            422,
            {"field": field_name},
        )
    if not _LOOKUP_RE.match(value):
        return _err(
            "invalid_query_param",
            f"{field_name} contains disallowed characters",
            422,
            {"field": field_name},
        )
    return None


@pos_bp.route("/availability", methods=["GET"])
@require_wms_token
@limiter.limit("120 per minute")
@with_db
def availability():
    barcode = request.args.get("barcode")
    sku = request.args.get("sku")

    if (barcode and sku) or (not barcode and not sku):
        return _err(
            "invalid_query_param",
            "exactly one of barcode or sku is required",
            422,
            {"field": "barcode|sku"},
        )

    if barcode is not None:
        err = _validate_lookup_value(barcode, "barcode")
        if err is not None:
            return err
    if sku is not None:
        err = _validate_lookup_value(sku, "sku")
        if err is not None:
            return err

    token_warehouse_ids = list(g.current_token.get("warehouse_ids") or [])

    if barcode is not None:
        item = g.db.execute(
            text(
                """
                SELECT item_id, sku, item_name, is_active
                  FROM items
                 WHERE sku = :barcode
                    OR barcode_aliases @> CAST(:barcode_json AS jsonb)
                 LIMIT 1
                """
            ),
            {"barcode": barcode, "barcode_json": json.dumps([barcode])},
        ).fetchone()
    else:
        item = g.db.execute(
            text(
                """
                SELECT item_id, sku, item_name, is_active
                  FROM items
                 WHERE sku = :sku
                 LIMIT 1
                """
            ),
            {"sku": sku},
        ).fetchone()

    if item is None or not item.is_active:
        return _err("item_not_found", "no item matches the given identifier", 404)

    if not token_warehouse_ids:
        return _err("item_not_found", "no item matches the given identifier", 404)

    rows = g.db.execute(
        text(
            """
            SELECT w.warehouse_code,
                   w.warehouse_name,
                   b.bin_code,
                   SUM(inv.quantity_on_hand - inv.quantity_allocated) AS qty
              FROM inventory inv
              JOIN warehouses w ON w.warehouse_id = inv.warehouse_id
              JOIN bins b       ON b.bin_id       = inv.bin_id
             WHERE inv.item_id      = :item_id
               AND inv.warehouse_id = ANY(:wh_ids)
             GROUP BY w.warehouse_code, w.warehouse_name, b.bin_code
             HAVING SUM(inv.quantity_on_hand - inv.quantity_allocated) > 0
             ORDER BY w.warehouse_code, b.bin_code
            """
        ),
        {"item_id": item.item_id, "wh_ids": token_warehouse_ids},
    ).fetchall()

    if not rows:
        leak = g.db.execute(
            text(
                """
                SELECT 1
                  FROM inventory inv
                 WHERE inv.item_id      = :item_id
                   AND inv.warehouse_id != ALL(:wh_ids)
                   AND (inv.quantity_on_hand - inv.quantity_allocated) > 0
                 LIMIT 1
                """
            ),
            {"item_id": item.item_id, "wh_ids": token_warehouse_ids},
        ).fetchone()
        if leak is not None:
            return _err("item_not_found", "no item matches the given identifier", 404)

    availability_by_warehouse = []
    current = None
    for r in rows:
        if current is None or current["warehouse_id"] != r.warehouse_code:
            if current is not None:
                availability_by_warehouse.append(current)
            current = {
                "warehouse_id":   r.warehouse_code,
                "warehouse_name": r.warehouse_name,
                "qty_available":  0,
                "bins":           [],
            }
        current["bins"].append({
            "bin_id":   r.bin_code,
            "bin_name": r.bin_code,
            "qty":      int(r.qty),
        })
        current["qty_available"] += int(r.qty)
    if current is not None:
        availability_by_warehouse.append(current)

    body = {
        "sku":          item.sku,
        "name":         item.item_name,
        "barcode":      item.sku,
        "is_taxable":   True,
        "availability": availability_by_warehouse,
    }
    return _draft_response(body, 200)


def _classify_line(row, token_warehouse_ids):
    if row.item_id is None:
        return "sku_not_found", None
    if not row.is_active:
        return "item_inactive", None
    if row.warehouse_id is None:
        return "warehouse_not_found", None
    if row.warehouse_id not in token_warehouse_ids:
        return "warehouse_not_in_scope", None
    if row.bin_id is None:
        return "bin_not_found", None
    available = int(row.available)
    if available < int(row.requested_qty):
        return "insufficient_stock", available
    return None, None


@pos_bp.route("/sales-orders/<so_number>", methods=["GET"])
@require_wms_token
@limiter.limit("120 per minute")
@with_db
def sales_order_lookup(so_number):
    err = _validate_lookup_value(so_number, "so_number")
    if err is not None:
        return err

    token_warehouse_ids = list(g.current_token.get("warehouse_ids") or [])
    if not token_warehouse_ids:
        return _err("order_not_found", "no order matches the given number", 404)

    so = g.db.execute(
        text(
            """
            SELECT so.so_id, so.so_number, so.external_id, so.order_type,
                   so.status, so.order_source, so.customer_name,
                   so.customer_phone,
                   so.shipping_address_name, so.shipping_address_line1,
                   so.shipping_address_line2, so.shipping_address_city,
                   so.shipping_address_state, so.shipping_address_postal_code,
                   so.shipping_address_country, so.shipping_address_phone,
                   w.warehouse_code
              FROM sales_orders so
              JOIN warehouses w ON w.warehouse_id = so.warehouse_id
             WHERE so.so_number = :son
               AND so.warehouse_id = ANY(:wh_ids)
             LIMIT 1
            """
        ),
        {"son": so_number, "wh_ids": token_warehouse_ids},
    ).fetchone()
    if so is None:
        return _err("order_not_found", "no order matches the given number", 404)

    lines = g.db.execute(
        text(
            """
            SELECT sol.so_line_id, sol.item_id, i.sku, i.item_name,
                   sol.quantity_ordered, sol.quantity_shipped, sol.line_number
              FROM sales_order_lines sol
              JOIN items i ON i.item_id = sol.item_id
             WHERE sol.so_id = :so_id
             ORDER BY sol.line_number, sol.so_line_id
            """
        ),
        {"so_id": so.so_id},
    ).fetchall()

    ship_addr = None
    if so.shipping_address_line1:
        ship_addr = {
            "name": so.shipping_address_name,
            "line1": so.shipping_address_line1,
            "line2": so.shipping_address_line2,
            "city": so.shipping_address_city,
            "state": so.shipping_address_state,
            "postal_code": so.shipping_address_postal_code,
            "country": so.shipping_address_country,
            "phone": so.shipping_address_phone,
        }

    return _draft_response(
        {
            "so_id": so.so_id,
            "so_number": so.so_number,
            "external_id": str(so.external_id),
            "order_type": so.order_type,
            "status": so.status,
            "order_source": so.order_source,
            "customer_name": so.customer_name,
            "customer_phone": so.customer_phone,
            "shipping_address": ship_addr,
            "warehouse_code": so.warehouse_code,
            "lines": [
                {
                    "so_line_id": ln.so_line_id,
                    "item_id": ln.item_id,
                    "sku": ln.sku,
                    "item_name": ln.item_name,
                    "quantity_ordered": ln.quantity_ordered,
                    "quantity_shipped": ln.quantity_shipped,
                    "line_number": ln.line_number,
                }
                for ln in lines
            ],
        }
    )


@pos_bp.route("/validate-cart", methods=["POST"])
@require_wms_token
@limiter.limit("60 per minute")
@with_db
def validate_cart():
    cap_bytes = get_max_body_kb() * 1024
    if request.content_length is not None and request.content_length > cap_bytes:
        return _err(
            "body_too_large",
            "request body exceeds SEA_POS_MAX_BODY_KB",
            413,
            {"max_body_kb": get_max_body_kb()},
        )

    try:
        body = ValidateCartBody.model_validate(request.get_json(silent=False))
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

    token_warehouse_ids = list(g.current_token.get("warehouse_ids") or [])

    rows = g.db.execute(
        text(
            """
            SELECT i.idx,
                   i.sku, i.warehouse_code, i.bin_code, i.requested_qty,
                   itm.item_id, itm.is_active,
                   w.warehouse_id,
                   b.bin_id,
                   COALESCE(SUM(inv.quantity_on_hand - inv.quantity_allocated), 0) AS available
              FROM unnest(
                       CAST(:idxs       AS int[]),
                       CAST(:skus       AS text[]),
                       CAST(:wh_codes   AS text[]),
                       CAST(:bin_codes  AS text[]),
                       CAST(:qtys       AS int[])
                   ) AS i(idx, sku, warehouse_code, bin_code, requested_qty)
              LEFT JOIN items      itm ON itm.sku            = i.sku
              LEFT JOIN warehouses w   ON w.warehouse_code   = i.warehouse_code
              LEFT JOIN bins       b   ON b.bin_code         = i.bin_code
                                       AND b.warehouse_id    = w.warehouse_id
              LEFT JOIN inventory  inv ON inv.item_id        = itm.item_id
                                       AND inv.bin_id        = b.bin_id
                                       AND inv.warehouse_id  = w.warehouse_id
             GROUP BY i.idx, i.sku, i.warehouse_code, i.bin_code, i.requested_qty,
                      itm.item_id, itm.is_active, w.warehouse_id, b.bin_id
             ORDER BY i.idx
            """
        ),
        {
            "idxs":      list(range(len(body.lines))),
            "skus":      [ln.sku for ln in body.lines],
            "wh_codes":  [ln.warehouse_id for ln in body.lines],
            "bin_codes": [ln.bin_id for ln in body.lines],
            "qtys":      [ln.quantity for ln in body.lines],
        },
    ).fetchall()

    conflicts = []
    for row in rows:
        reason, available_qty = _classify_line(row, token_warehouse_ids)
        if reason is None:
            continue
        entry = {
            "line_index":    row.idx,
            "sku":           row.sku,
            "warehouse_id":  row.warehouse_code,
            "bin_id":        row.bin_code,
            "requested_qty": int(row.requested_qty),
            "reason":        reason,
        }
        if available_qty is not None:
            entry["available_qty"] = available_qty
        conflicts.append(entry)

    if not conflicts:
        return _draft_response({"valid": True}, 200)

    return _draft_response({"valid": False, "conflicts": conflicts}, 409)


def _replay_response(cached_body, headers=None):
    extra = {"X-Idempotent-Replay": "true"}
    if headers:
        extra.update(headers)
    return _draft_response(cached_body, 200, extra_headers=extra)


def _pydantic_invalid_body(exc):
    first = exc.errors()[0]
    field = ".".join(str(p) for p in first.get("loc", ()))
    return _err(
        "invalid_body",
        "body failed schema validation",
        422,
        {"field": field, "reason": first.get("type", "value_error")},
    )


def _set_lock_timeouts(db):
    lock_ms, stmt_ms = lock_timeouts_ms()
    try:
        db.execute(text(f"SET LOCAL lock_timeout = '{int(lock_ms)}ms'"))
        db.execute(text(f"SET LOCAL statement_timeout = '{int(stmt_ms)}ms'"))
    except OperationalError:
        pass


@pos_bp.route("/checkout", methods=["POST"])
@require_wms_token
@limiter.limit(
    "30 per minute",
    exempt_when=lambda: getattr(g, "_pos_replay_hit", False),
)
@with_db
def checkout():
    cap_bytes = get_max_body_kb() * 1024
    if request.content_length is not None and request.content_length > cap_bytes:
        return _err(
            "body_too_large",
            "request body exceeds SEA_POS_MAX_BODY_KB",
            413,
            {"max_body_kb": get_max_body_kb()},
        )

    try:
        body = CheckoutBody.model_validate(request.get_json(silent=False))
    except ValidationError as exc:
        return _pydantic_invalid_body(exc)
    except Exception:
        return _err("invalid_body", "body is not valid JSON", 422)

    body_dict = body.model_dump(mode="json")

    body_hash = canonical_body_sha256(body_dict)
    idempotency_key_str = body_dict["idempotency_key"]

    token_warehouse_ids = list(g.current_token.get("warehouse_ids") or [])

    cached = g.db.execute(
        text(
            """
            SELECT so_id, so_number, idempotency_body_hash, cached_response_body
              FROM sales_orders
             WHERE idempotency_key = :key
             LIMIT 1
            """
        ),
        {"key": idempotency_key_str},
    ).fetchone()
    if cached is not None:
        if cached.idempotency_body_hash != body_hash:
            return _err(
                "idempotency_key_reused_with_different_body",
                "idempotency_key matches an existing SO but body differs",
                409,
                {"existing_so_id": cached.so_number},
            )
        if cached.cached_response_body is not None:
            g._pos_replay_hit = True
            return _replay_response(cached.cached_response_body)

    wh_codes = sorted({ln.warehouse_id for ln in body.lines})
    wh_rows = g.db.execute(
        text(
            "SELECT warehouse_id, warehouse_code FROM warehouses "
            " WHERE warehouse_code = ANY(:codes)"
        ),
        {"codes": wh_codes},
    ).fetchall()
    wh_code_to_id = {r.warehouse_code: r.warehouse_id for r in wh_rows}
    for idx, ln in enumerate(body.lines):
        wh_id = wh_code_to_id.get(ln.warehouse_id)
        if wh_id is None:
            continue
        if wh_id not in token_warehouse_ids:
            return _err(
                "warehouse_not_in_scope",
                "token cannot fulfill from this warehouse",
                403,
                {"line_index": idx, "warehouse_id": ln.warehouse_id},
            )

    _set_lock_timeouts(g.db)

    try:
        resolved = g.db.execute(
            text(
                """
                SELECT i.idx,
                       i.sku, i.warehouse_code, i.bin_code, i.requested_qty,
                       itm.item_id, itm.is_active,
                       itm.external_id AS item_external_id, itm.item_name,
                       w.warehouse_id,
                       b.bin_id
                  FROM unnest(
                           CAST(:idxs       AS int[]),
                           CAST(:skus       AS text[]),
                           CAST(:wh_codes   AS text[]),
                           CAST(:bin_codes  AS text[]),
                           CAST(:qtys       AS int[])
                       ) AS i(idx, sku, warehouse_code, bin_code, requested_qty)
                  LEFT JOIN items      itm ON itm.sku           = i.sku
                  LEFT JOIN warehouses w   ON w.warehouse_code  = i.warehouse_code
                  LEFT JOIN bins       b   ON b.bin_code        = i.bin_code
                                           AND b.warehouse_id   = w.warehouse_id
                 ORDER BY i.idx
                """
            ),
            {
                "idxs":      list(range(len(body.lines))),
                "skus":      [ln.sku for ln in body.lines],
                "wh_codes":  [ln.warehouse_id for ln in body.lines],
                "bin_codes": [ln.bin_id for ln in body.lines],
                "qtys":      [ln.quantity for ln in body.lines],
            },
        ).fetchall()
    except OperationalError as exc:
        if isinstance(exc.orig, (LockNotAvailable, QueryCanceled)):
            g.db.rollback()
            return _lock_contention()
        raise

    is_backorder = bool(body.backorder)
    for row in resolved:
        unresolved = row.item_id is None or not row.is_active
        if not is_backorder:
            unresolved = unresolved or row.warehouse_id is None or row.bin_id is None
        if unresolved:
            g.db.rollback()
            return _err(
                "fulfillment_failed",
                "could not resolve sku for line" if is_backorder
                else "could not resolve sku / warehouse / bin for line",
                422,
                {
                    "failed_line_index": row.idx,
                    "sku":              row.sku,
                    "warehouse_id":     row.warehouse_code,
                    "bin_id":           row.bin_code,
                },
            )

    so_id = g.db.execute(
        text("SELECT nextval('sales_orders_so_id_seq')")
    ).scalar()
    order_type = body.order_type or "sale"
    parent_so_id = None
    if order_type in ("replacement", "exchange"):
        if not body.parent_so_number:
            return _err(
                "parent_so_required",
                "replacement / exchange requires parent_so_number",
                422,
                {"field": "parent_so_number"},
            )
        token_warehouse_ids = list(g.current_token.get("warehouse_ids") or [])
        parent = g.db.execute(
            text(
                """
                SELECT so_id, so_number FROM sales_orders
                 WHERE so_number = :pn AND warehouse_id = ANY(:wh)
                 LIMIT 1
                """
            ),
            {"pn": body.parent_so_number, "wh": token_warehouse_ids},
        ).fetchone()
        if parent is None:
            return _err(
                "parent_so_not_found",
                "no order matches parent_so_number",
                404,
            )
        parent_so_id = parent.so_id
        so_number = mint_child_so_number(
            g.db,
            parent_so_id=parent.so_id,
            parent_so_number=parent.so_number,
            order_type=order_type,
        )
    else:
        so_number = f"POS-{so_id}"

    if is_backorder:
        bo_code = _backorder_warehouse_code()
        if bo_code:
            bo_wh = g.db.execute(
                text(
                    "SELECT warehouse_id, warehouse_code FROM warehouses "
                    " WHERE warehouse_code = :code LIMIT 1"
                ),
                {"code": bo_code},
            ).fetchone()
        else:
            rows = g.db.execute(
                text(
                    "SELECT warehouse_id, warehouse_code FROM warehouses "
                    " ORDER BY warehouse_id LIMIT 2"
                )
            ).fetchall()
            bo_wh = rows[0] if len(rows) == 1 else None
        if bo_wh is None:
            g.db.rollback()
            return _err(
                "backorder_warehouse_unavailable",
                (
                    f"no warehouse with code '{bo_code}' "
                    "for backorder fulfillment"
                    if bo_code
                    else "set BACKORDER_WAREHOUSE_CODE to the warehouse that "
                         "receives restock; it cannot be inferred when the "
                         "deployment has more than one warehouse"
                ),
                422,
            )
        header_wh_id = bo_wh.warehouse_id
        header_wh_code = bo_wh.warehouse_code
    else:
        header_wh_id = resolved[0].warehouse_id
        header_wh_code = resolved[0].warehouse_code

    if is_backorder:
        header_status = SO_WAITING_STOCK
        header_shipped_at = None
    else:
        header_status = "OPEN" if body.is_phone_order else "SHIPPED"
        header_shipped_at = None if body.is_phone_order else body.completed_at
    header_backorder_opened_at = (
        datetime.now(timezone.utc) if is_backorder else None
    )
    header_order_origin = body.order_origin
    header_ship_address = body.ship_address if body.is_phone_order else None
    header_ship = body.shipping_address if body.is_phone_order else None
    header_shipping_paid = Decimal(body.payment_summary.shipping_cents) / 100
    header_order_total = Decimal(body.payment_summary.total_cents) / 100
    header_ship_method = body.ship_method if body.is_phone_order else None
    header_memo = (body.memo or "").strip() or None
    so_external_id = str(_uuid.uuid4())
    try:
        inserted = g.db.execute(
            text(
                """
                INSERT INTO sales_orders (
                    so_id, so_number, so_barcode, status, warehouse_id,
                    created_by, created_at, shipped_at, external_id,
                    order_source, order_type, parent_so_id, order_origin,
                    customer_name, customer_phone, customer_email, ship_address,
                    shipping_address_name, shipping_address_line1,
                    shipping_address_line2, shipping_address_city,
                    shipping_address_state, shipping_address_postal_code,
                    shipping_address_country, shipping_address_phone,
                    order_total, customer_shipping_paid, ship_method, memo,
                    backorder_opened_at,
                    external_txn_ref, idempotency_key, idempotency_body_hash
                ) VALUES (
                    :so_id, :so_number, :so_number, :status, :wh_id,
                    'pos', NOW(), :shipped_at, :ext_id,
                    'pos', :order_type, :parent_so_id, :order_origin,
                    :customer_name, :customer_phone, :customer_email, :ship_address,
                    :ship_name, :ship_line1, :ship_line2, :ship_city,
                    :ship_state, :ship_postal, :ship_country, :ship_phone,
                    :order_total, :shipping_paid, :ship_method, :memo,
                    :backorder_opened_at,
                    :external_txn_ref, :idempotency_key, :body_hash
                )
                ON CONFLICT (idempotency_key) DO NOTHING
                RETURNING so_id
                """
            ),
            {
                "so_id":            so_id,
                "so_number":        so_number,
                "status":           header_status,
                "wh_id":            header_wh_id,
                "shipped_at":       header_shipped_at,
                "ext_id":           so_external_id,
                "order_origin":     header_order_origin,
                "order_type":       order_type,
                "parent_so_id":     parent_so_id,
                "customer_name":    body.customer_name,
                "customer_phone":   body.customer_phone,
                "customer_email":   body.customer_email,
                "ship_address":     header_ship_address,
                "ship_name":        header_ship.name if header_ship else None,
                "ship_line1":       header_ship.line1 if header_ship else None,
                "ship_line2":       header_ship.line2 if header_ship else None,
                "ship_city":        header_ship.city if header_ship else None,
                "ship_state":       header_ship.state if header_ship else None,
                "ship_postal":      header_ship.postal_code if header_ship else None,
                "ship_country":     header_ship.country if header_ship else None,
                "ship_phone":       header_ship.phone if header_ship else None,
                "order_total":      header_order_total,
                "shipping_paid":    header_shipping_paid,
                "ship_method":      header_ship_method,
                "memo":             header_memo,
                "backorder_opened_at": header_backorder_opened_at,
                "external_txn_ref": body.external_txn_ref,
                "idempotency_key":  idempotency_key_str,
                "body_hash":        body_hash,
            },
        ).fetchone()
    except OperationalError as exc:
        if isinstance(exc.orig, (LockNotAvailable, QueryCanceled)):
            g.db.rollback()
            return _lock_contention()
        raise

    if inserted is None:
        peer = g.db.execute(
            text(
                """
                SELECT so_number, idempotency_body_hash, cached_response_body
                  FROM sales_orders
                 WHERE idempotency_key = :key
                """
            ),
            {"key": idempotency_key_str},
        ).fetchone()
        g.db.rollback()
        if peer is None:
            return _lock_contention()
        if peer.idempotency_body_hash != body_hash:
            return _err(
                "idempotency_key_reused_with_different_body",
                "idempotency_key matches an existing SO but body differs",
                409,
                {"existing_so_id": peer.so_number},
            )
        if peer.cached_response_body is None:
            return _lock_contention()
        g._pos_replay_hit = True
        return _replay_response(peer.cached_response_body)

    if is_backorder:
        for r in resolved:
            ln = body.lines[r.idx]
            g.db.execute(
                text(
                    """
                    INSERT INTO sales_order_lines (
                        so_id, item_id, quantity_ordered, quantity_allocated,
                        quantity_picked, quantity_packed, quantity_shipped,
                        line_number, status
                    ) VALUES (
                        :so_id, :item_id, :qty, 0,
                        0, 0, 0,
                        :line_number, 'PENDING'
                    )
                    """
                ),
                {
                    "so_id":       so_id,
                    "item_id":     r.item_id,
                    "qty":         ln.quantity,
                    "line_number": r.idx + 1,
                },
            )
        emit_event(
            g.db,
            event_type="backorder.opened",
            event_version=1,
            aggregate_type="sales_order",
            aggregate_id=so_id,
            aggregate_external_id=so_external_id,
            warehouse_id=header_wh_id,
            source_txn_id=idempotency_key_str,
            payload={
                "backorder_so_external_id": so_external_id,
                "backorder_so_number": so_number,
                "parent_so_external_id": None,
                "parent_so_number": None,
                "warehouse_id": header_wh_id,
                "customer_name": body.customer_name,
                "items": [
                    {
                        "item_external_id": str(r.item_external_id),
                        "sku": r.sku,
                        "item_name": r.item_name,
                        "qty": r.requested_qty,
                    }
                    for r in resolved
                ],
                "opened_by_user_external_id": get_user_external_id(
                    g.db, body.cashier_id
                ),
                "opened_at": header_backorder_opened_at.isoformat().replace(
                    "+00:00", "Z"
                ),
            },
        )
    else:
        sorted_resolved = sorted(
            resolved,
            key=lambda r: (r.item_id, r.bin_id),
        )
        try:
            for r in sorted_resolved:
                ln = body.lines[r.idx]
                inv = g.db.execute(
                    text(
                        """
                        SELECT inventory_id, quantity_on_hand, quantity_allocated
                          FROM inventory
                         WHERE item_id = :item_id
                           AND warehouse_id = :wh_id
                           AND bin_id = :bin_id
                         ORDER BY inventory_id
                         LIMIT 1
                         FOR UPDATE
                        """
                    ),
                    {
                        "item_id": r.item_id,
                        "wh_id":   r.warehouse_id,
                        "bin_id":  r.bin_id,
                    },
                ).fetchone()
                available = 0 if inv is None else (
                    int(inv.quantity_on_hand) - int(inv.quantity_allocated)
                )
                if inv is None or available < ln.quantity:
                    g.db.rollback()
                    return _err(
                        "fulfillment_failed",
                        f"could not decrement inventory for line {r.idx}",
                        422,
                        {
                            "failed_line_index": r.idx,
                            "sku":               r.sku,
                            "warehouse_id":      r.warehouse_code,
                            "bin_id":            r.bin_code,
                            "available_qty":     available,
                        },
                    )
                if body.is_phone_order:
                    g.db.execute(
                        text(
                            """
                            INSERT INTO sales_order_lines (
                                so_id, item_id, quantity_ordered, quantity_allocated,
                                quantity_picked, quantity_packed, quantity_shipped,
                                line_number, status
                            ) VALUES (
                                :so_id, :item_id, :qty, :qty,
                                0, 0, 0,
                                :line_number, 'OPEN'
                            )
                            """
                        ),
                        {
                            "so_id":       so_id,
                            "item_id":     r.item_id,
                            "qty":         ln.quantity,
                            "line_number": r.idx + 1,
                        },
                    )
                    g.db.execute(
                        text(
                            """
                            UPDATE inventory
                               SET quantity_allocated = quantity_allocated + :qty,
                                   updated_at         = NOW()
                             WHERE inventory_id = :inventory_id
                            """
                        ),
                        {"qty": ln.quantity, "inventory_id": inv.inventory_id},
                    )
                else:
                    g.db.execute(
                        text(
                            """
                            INSERT INTO sales_order_lines (
                                so_id, item_id, quantity_ordered, quantity_allocated,
                                quantity_picked, quantity_packed, quantity_shipped,
                                line_number, status
                            ) VALUES (
                                :so_id, :item_id, :qty, 0,
                                :qty, :qty, :qty,
                                :line_number, 'SHIPPED'
                            )
                            """
                        ),
                        {
                            "so_id":       so_id,
                            "item_id":     r.item_id,
                            "qty":         ln.quantity,
                            "line_number": r.idx + 1,
                        },
                    )
                    g.db.execute(
                        text(
                            """
                            UPDATE inventory
                               SET quantity_on_hand = quantity_on_hand - :qty,
                                   updated_at       = NOW()
                             WHERE inventory_id = :inventory_id
                            """
                        ),
                        {"qty": ln.quantity, "inventory_id": inv.inventory_id},
                    )
        except OperationalError as exc:
            if isinstance(exc.orig, (LockNotAvailable, QueryCanceled)):
                g.db.rollback()
                return _lock_contention()
            raise

    if order_type == "exchange" and parent_so_id is not None and body.returned_items:
        rma_lines = []
        for ri in body.returned_items:
            item_row = g.db.execute(
                text("SELECT item_id FROM items WHERE sku = :sku"),
                {"sku": ri.sku},
            ).fetchone()
            if item_row is None:
                g.db.rollback()
                return _err(
                    "returned_item_unknown_sku",
                    f"returned item SKU '{ri.sku}' does not exist",
                    422,
                    {"sku": ri.sku},
                )
            orig_line = g.db.execute(
                text(
                    """
                    SELECT so_line_id FROM sales_order_lines
                     WHERE so_id = :pid AND item_id = :iid
                     ORDER BY so_line_id
                     LIMIT 1
                    """
                ),
                {"pid": parent_so_id, "iid": item_row.item_id},
            ).fetchone()
            if orig_line is None:
                g.db.rollback()
                return _err(
                    "returned_item_not_on_parent",
                    f"returned item SKU '{ri.sku}' is not on order "
                    f"{body.parent_so_number}",
                    422,
                    {"sku": ri.sku, "parent_so_number": body.parent_so_number},
                )
            rma_lines.append(
                {
                    "item_id": item_row.item_id,
                    "quantity": ri.quantity,
                    "original_so_line_id": orig_line.so_line_id,
                }
            )
        if rma_lines:
            create_rma(
                g.db,
                original_so_id=parent_so_id,
                lines=rma_lines,
                created_by="pos",
            )

    audit_lines = [
        {
            "sku":              ln.sku,
            "warehouse_id":     ln.warehouse_id,
            "bin_id":           ln.bin_id,
            "quantity":         ln.quantity,
            "unit_price_cents": ln.unit_price_cents,
            "tax_cents":        ln.tax_cents,
            "line_total_cents": ln.line_total_cents,
        }
        for ln in body.lines
    ]
    write_audit_log(
        g.db,
        action_type=ACTION_POS_CHECKOUT,
        entity_type="SO",
        entity_id=so_id,
        user_id=body.cashier_id,
        warehouse_id=header_wh_id,
        details={
            "idempotency_key":  idempotency_key_str,
            "external_txn_ref": body.external_txn_ref,
            "terminal_id":      body.terminal_id,
            "so_number":        so_number,
            "shipping_cents":   body.payment_summary.shipping_cents,
            "total_cents":      body.payment_summary.total_cents,
            "payment_method":   body.payment_summary.method,
            "header_warehouse": header_wh_code,
            "is_phone_order":   body.is_phone_order,
            "customer_name":    body.customer_name,
            "customer_phone":   body.customer_phone,
            "customer_email":   body.customer_email,
            "ship_address":     body.ship_address,
            "ship_method":      header_ship_method,
            "memo":             header_memo,
            "lines":            audit_lines,
        },
    )

    response_body_dict = {
        "so_id":     so_number,
        "so_number": so_number,
        "replayed":  False,
    }
    g.db.execute(
        text(
            """
            UPDATE sales_orders
               SET cached_response_body = CAST(:body AS jsonb)
             WHERE so_id = :so_id
            """
        ),
        {
            "so_id": so_id,
            "body":  json.dumps(response_body_dict),
        },
    )

    g.db.commit()

    return _draft_response(response_body_dict, 200)


_REFUND_WINDOW_DAYS = 90


def _bulk_resolve_locations(db, lines_locations):
    return db.execute(
        text(
            """
            SELECT i.idx, i.sku, i.warehouse_code, i.bin_code, i.qty,
                   itm.item_id,
                   w.warehouse_id,
                   b.bin_id
              FROM unnest(
                       CAST(:idxs       AS int[]),
                       CAST(:skus       AS text[]),
                       CAST(:wh_codes   AS text[]),
                       CAST(:bin_codes  AS text[]),
                       CAST(:qtys       AS int[])
                   ) AS i(idx, sku, warehouse_code, bin_code, qty)
              LEFT JOIN items      itm ON itm.sku           = i.sku
              LEFT JOIN warehouses w   ON w.warehouse_code  = i.warehouse_code
              LEFT JOIN bins       b   ON b.bin_code        = i.bin_code
                                       AND b.warehouse_id   = w.warehouse_id
             ORDER BY i.idx
            """
        ),
        {
            "idxs":      list(range(len(lines_locations))),
            "skus":      [ln["sku"] for ln in lines_locations],
            "wh_codes":  [ln["warehouse_id"] for ln in lines_locations],
            "bin_codes": [ln["bin_id"] for ln in lines_locations],
            "qtys":      [ln["quantity"] for ln in lines_locations],
        },
    ).fetchall()


@pos_bp.route("/refund", methods=["POST"])
@require_wms_token
@limiter.limit(
    "10 per minute",
    exempt_when=lambda: getattr(g, "_pos_replay_hit", False),
)
@with_db
def refund():
    cap_bytes = get_max_body_kb() * 1024
    if request.content_length is not None and request.content_length > cap_bytes:
        return _err(
            "body_too_large",
            "request body exceeds SEA_POS_MAX_BODY_KB",
            413,
            {"max_body_kb": get_max_body_kb()},
        )

    try:
        body = RefundBody.model_validate(request.get_json(silent=False))
    except ValidationError as exc:
        return _pydantic_invalid_body(exc)
    except Exception:
        return _err("invalid_body", "body is not valid JSON", 422)

    body_dict = body.model_dump(mode="json")
    body_hash = canonical_body_sha256(body_dict)
    idempotency_key_str = body_dict["idempotency_key"]

    token_warehouse_ids = list(g.current_token.get("warehouse_ids") or [])

    cached = g.db.execute(
        text(
            """
            SELECT so_id, so_number, idempotency_body_hash, cached_response_body
              FROM sales_orders
             WHERE idempotency_key = :key
             LIMIT 1
            """
        ),
        {"key": idempotency_key_str},
    ).fetchone()
    if cached is not None:
        if cached.idempotency_body_hash != body_hash:
            return _err(
                "idempotency_key_reused_with_different_body",
                "idempotency_key matches an existing refund but body differs",
                409,
                {"existing_refund_so_id": cached.so_number},
            )
        if cached.cached_response_body is not None:
            g._pos_replay_hit = True
            return _replay_response(cached.cached_response_body)

    _set_lock_timeouts(g.db)

    if not token_warehouse_ids:
        return _err("original_so_not_found", "no POS SO found with the given id", 404)

    try:
        original = g.db.execute(
            text(
                """
                SELECT so_id, so_number, status, warehouse_id, created_at,
                       order_source, order_type,
                       refunded_at, refund_so_id
                  FROM sales_orders
                 WHERE so_number      = :osn
                   AND order_source   = 'pos'
                   AND order_type     = 'sale'
                   AND warehouse_id   = ANY(:wh_ids)
                 FOR UPDATE
                """
            ),
            {
                "osn":     body.original_so_id,
                "wh_ids":  token_warehouse_ids,
            },
        ).fetchone()
    except OperationalError as exc:
        if isinstance(exc.orig, (LockNotAvailable, QueryCanceled)):
            g.db.rollback()
            return _lock_contention()
        raise

    if original is None:
        g.db.rollback()
        return _err("original_so_not_found", "no POS SO found with the given id", 404)

    if original.refunded_at is not None or original.refund_so_id is not None:
        existing_refund_so_number = None
        if original.refund_so_id is not None:
            row = g.db.execute(
                text("SELECT so_number FROM sales_orders WHERE so_id = :id"),
                {"id": original.refund_so_id},
            ).fetchone()
            if row is not None:
                existing_refund_so_number = row.so_number
        g.db.rollback()
        return _err(
            "already_refunded",
            "original SO has already been refunded",
            422,
            {"existing_refund_so_id": existing_refund_so_number},
        )

    if original.status != "SHIPPED":
        g.db.rollback()
        return _err("original_so_not_found", "no POS SO found with the given id", 404)

    window_check = g.db.execute(
        text(
            "SELECT (:created_at >= NOW() - INTERVAL '90 days') AS within_window"
        ),
        {"created_at": original.created_at},
    ).fetchone()
    if not window_check.within_window:
        g.db.rollback()
        return _err(
            "refund_window_expired",
            f"original sale is older than {_REFUND_WINDOW_DAYS} days",
            422,
            {"original_created_at": original.created_at.isoformat()},
        )

    audit_row = g.db.execute(
        text(
            """
            SELECT details
              FROM audit_log
             WHERE entity_type = 'SO'
               AND entity_id   = :so_id
               AND action_type = :action
             ORDER BY log_id ASC
             LIMIT 1
            """
        ),
        {"so_id": original.so_id, "action": ACTION_POS_CHECKOUT},
    ).fetchone()
    if audit_row is None:
        g.db.rollback()
        return _err(
            "original_so_not_found",
            "audit details missing for original SO",
            404,
        )

    audit_details = audit_row.details or {}
    original_payment_method = audit_details.get("payment_method")
    refund_method = body.refund_summary.method
    if original_payment_method != refund_method:
        g.db.rollback()
        return _err(
            "tender_mismatch",
            f"{original_payment_method} sale cannot be refunded as {refund_method}",
            422,
            {
                "original_method": original_payment_method,
                "refund_method":   refund_method,
            },
        )

    original_lines_locations = audit_details.get("lines") or []
    if not original_lines_locations:
        g.db.rollback()
        return _err(
            "original_so_not_found",
            "audit details carry no line locations",
            404,
        )

    resolved = _bulk_resolve_locations(g.db, original_lines_locations)
    for r in resolved:
        if r.item_id is None or r.warehouse_id is None or r.bin_id is None:
            g.db.rollback()
            return _err(
                "original_so_not_found",
                "could not resolve original line locations",
                404,
            )

    original_by_loc: dict = {}
    original_by_item: dict = {}
    item_to_sku: dict = {}
    for r in resolved:
        loc = (r.sku, r.warehouse_code, r.bin_code)
        original_by_loc[loc] = original_by_loc.get(loc, 0) + int(r.qty)
        original_by_item[r.item_id] = original_by_item.get(r.item_id, 0) + int(r.qty)
        item_to_sku[r.item_id] = r.sku

    if body.lines is not None:
        requested_locations = [
            {
                "sku":          ln.sku,
                "warehouse_id": ln.warehouse_id,
                "bin_id":       ln.bin_id,
                "quantity":     ln.quantity,
            }
            for ln in body.lines
        ]
        lines_to_refund = _bulk_resolve_locations(g.db, requested_locations)
        for r in lines_to_refund:
            if r.item_id is None or r.warehouse_id is None or r.bin_id is None:
                g.db.rollback()
                return _err(
                    "refund_line_not_in_order",
                    "refund line does not match an original sale line",
                    422,
                    {"sku": r.sku, "warehouse_id": r.warehouse_code, "bin_id": r.bin_code},
                )
        requested_by_loc: dict = {}
        requested_by_item: dict = {}
        for r in lines_to_refund:
            loc = (r.sku, r.warehouse_code, r.bin_code)
            requested_by_loc[loc] = requested_by_loc.get(loc, 0) + int(r.qty)
            requested_by_item[r.item_id] = requested_by_item.get(r.item_id, 0) + int(r.qty)
        for loc, q in requested_by_loc.items():
            if loc not in original_by_loc or q > original_by_loc[loc]:
                g.db.rollback()
                return _err(
                    "refund_line_not_in_order",
                    "refund line quantity exceeds the original sale line",
                    422,
                    {"sku": loc[0], "warehouse_id": loc[1], "bin_id": loc[2]},
                )
    else:
        lines_to_refund = resolved
        requested_by_item = dict(original_by_item)

    ar_rows = g.db.execute(
        text(
            """
            SELECT sol.item_id AS item_id,
                   COALESCE(SUM(-sol.quantity_shipped), 0) AS refunded
              FROM sales_orders      rso
              JOIN sales_order_lines sol ON sol.so_id = rso.so_id
             WHERE rso.parent_so_id = :oid
               AND rso.order_type   = 'refund'
             GROUP BY sol.item_id
            """
        ),
        {"oid": original.so_id},
    ).fetchall()
    already_refunded_by_item = {row.item_id: int(row.refunded) for row in ar_rows}
    for item_id, req in requested_by_item.items():
        shipped = original_by_item.get(item_id, 0)
        prior = already_refunded_by_item.get(item_id, 0)
        if prior + req > shipped:
            g.db.rollback()
            return _err(
                "refund_exceeds_remaining",
                "refund quantity exceeds the unrefunded remainder for an item",
                422,
                {
                    "sku":             item_to_sku.get(item_id),
                    "shipped":         shipped,
                    "already_refunded": prior,
                    "requested":       req,
                },
            )

    fully_refunded = all(
        already_refunded_by_item.get(item_id, 0) + requested_by_item.get(item_id, 0)
        == shipped
        for item_id, shipped in original_by_item.items()
    )

    refund_so_id = g.db.execute(
        text("SELECT nextval('sales_orders_so_id_seq')")
    ).scalar()
    refund_so_number = mint_child_so_number(
        g.db,
        parent_so_id=original.so_id,
        parent_so_number=original.so_number,
        order_type="refund",
    )

    refund_order_total = -Decimal(body.refund_summary.total_cents) / 100
    refund_shipping_paid = -Decimal(body.refund_summary.shipping_cents) / 100

    try:
        inserted = g.db.execute(
            text(
                """
                INSERT INTO sales_orders (
                    so_id, so_number, so_barcode, status, warehouse_id,
                    created_by, created_at, shipped_at, external_id,
                    order_source, order_type, parent_so_id,
                    order_total, customer_shipping_paid,
                    external_txn_ref, idempotency_key, idempotency_body_hash
                ) VALUES (
                    :so_id, :so_number, :so_number, 'SHIPPED', :wh_id,
                    'pos', NOW(), :shipped_at, :ext_id,
                    'pos', 'refund', :parent_so_id,
                    :order_total, :shipping_paid,
                    :external_txn_ref, :idempotency_key, :body_hash
                )
                ON CONFLICT (idempotency_key) DO NOTHING
                RETURNING so_id
                """
            ),
            {
                "so_id":            refund_so_id,
                "so_number":        refund_so_number,
                "wh_id":            original.warehouse_id,
                "shipped_at":       body.completed_at,
                "ext_id":           str(_uuid.uuid4()),
                "parent_so_id":     original.so_id,
                "order_total":      refund_order_total,
                "shipping_paid":    refund_shipping_paid,
                "external_txn_ref": body.external_refund_ref,
                "idempotency_key":  idempotency_key_str,
                "body_hash":        body_hash,
            },
        ).fetchone()
    except OperationalError as exc:
        if isinstance(exc.orig, (LockNotAvailable, QueryCanceled)):
            g.db.rollback()
            return _lock_contention()
        raise

    if inserted is None:
        peer = g.db.execute(
            text(
                """
                SELECT so_number, idempotency_body_hash, cached_response_body
                  FROM sales_orders
                 WHERE idempotency_key = :key
                """
            ),
            {"key": idempotency_key_str},
        ).fetchone()
        g.db.rollback()
        if peer is None:
            return _lock_contention()
        if peer.idempotency_body_hash != body_hash:
            return _err(
                "idempotency_key_reused_with_different_body",
                "idempotency_key matches an existing refund but body differs",
                409,
                {"existing_refund_so_id": peer.so_number},
            )
        if peer.cached_response_body is None:
            return _lock_contention()
        g._pos_replay_hit = True
        return _replay_response(peer.cached_response_body)

    sorted_resolved = sorted(lines_to_refund, key=lambda r: (r.item_id, r.bin_id))
    try:
        for r in sorted_resolved:
            qty = int(r.qty)
            inv = g.db.execute(
                text(
                    """
                    SELECT inventory_id, quantity_on_hand
                      FROM inventory
                     WHERE item_id      = :item_id
                       AND warehouse_id = :wh_id
                       AND bin_id       = :bin_id
                     ORDER BY inventory_id
                     LIMIT 1
                     FOR UPDATE
                    """
                ),
                {
                    "item_id": r.item_id,
                    "wh_id":   r.warehouse_id,
                    "bin_id":  r.bin_id,
                },
            ).fetchone()
            if inv is None:
                g.db.rollback()
                return _err(
                    "original_so_not_found",
                    "could not relocate original inventory row",
                    404,
                )
            g.db.execute(
                text(
                    """
                    INSERT INTO sales_order_lines (
                        so_id, item_id, quantity_ordered, quantity_allocated,
                        quantity_picked, quantity_packed, quantity_shipped,
                        line_number, status
                    ) VALUES (
                        :so_id, :item_id, :neg_qty, 0,
                        :neg_qty, :neg_qty, :neg_qty,
                        :line_number, 'SHIPPED'
                    )
                    """
                ),
                {
                    "so_id":       refund_so_id,
                    "item_id":     r.item_id,
                    "neg_qty":     -qty,
                    "line_number": r.idx + 1,
                },
            )
            g.db.execute(
                text(
                    """
                    UPDATE inventory
                       SET quantity_on_hand = quantity_on_hand + :qty,
                           updated_at       = NOW()
                     WHERE inventory_id = :inventory_id
                    """
                ),
                {"qty": qty, "inventory_id": inv.inventory_id},
            )
    except OperationalError as exc:
        if isinstance(exc.orig, (LockNotAvailable, QueryCanceled)):
            g.db.rollback()
            return _lock_contention()
        raise

    if fully_refunded:
        g.db.execute(
            text(
                """
                UPDATE sales_orders
                   SET refunded_at  = NOW(),
                       refund_so_id = :refund_so_id,
                       status       = 'REFUNDED'
                 WHERE so_id = :original_so_id
                """
            ),
            {
                "refund_so_id":   refund_so_id,
                "original_so_id": original.so_id,
            },
        )

    refunded_lines = [
        {
            "sku":          r.sku,
            "warehouse_id": r.warehouse_code,
            "bin_id":       r.bin_code,
            "quantity":     int(r.qty),
        }
        for r in lines_to_refund
    ]

    write_audit_log(
        g.db,
        action_type=ACTION_POS_REFUND,
        entity_type="SO",
        entity_id=refund_so_id,
        user_id=body.cashier_id,
        warehouse_id=original.warehouse_id,
        details={
            "idempotency_key":           idempotency_key_str,
            "external_refund_ref":       body.external_refund_ref,
            "original_external_txn_ref": body.original_external_txn_ref,
            "original_so_id":            body.original_so_id,
            "refund_so_number":          refund_so_number,
            "terminal_id":               body.terminal_id,
            "shipping_cents":            body.refund_summary.shipping_cents,
            "total_cents":               body.refund_summary.total_cents,
            "payment_method":            refund_method,
            "partial":                   body.lines is not None,
            "fully_refunded":            fully_refunded,
            "lines":                     refunded_lines,
        },
    )

    response_body_dict = {
        "refund_so_id":   refund_so_number,
        "original_so_id": original.so_number,
        "fully_refunded": fully_refunded,
        "replayed":       False,
    }
    g.db.execute(
        text(
            """
            UPDATE sales_orders
               SET cached_response_body = CAST(:body AS jsonb)
             WHERE so_id = :so_id
            """
        ),
        {
            "so_id": refund_so_id,
            "body":  json.dumps(response_body_dict),
        },
    )

    g.db.commit()

    return _draft_response(response_body_dict, 200)


@pos_bp.route("/reference-orders", methods=["POST"])
@require_wms_token
@limiter.limit(
    "30 per minute",
    exempt_when=lambda: getattr(g, "_pos_replay_hit", False),
)
@with_db
def reference_orders():
    cap_bytes = get_max_body_kb() * 1024
    if request.content_length is not None and request.content_length > cap_bytes:
        return _err(
            "body_too_large",
            "request body exceeds SEA_POS_MAX_BODY_KB",
            413,
            {"max_body_kb": get_max_body_kb()},
        )

    try:
        body = ReferenceOrderBody.model_validate(request.get_json(silent=False))
    except ValidationError as exc:
        return _pydantic_invalid_body(exc)
    except Exception:
        return _err("invalid_body", "body is not valid JSON", 422)

    token_warehouse_ids = list(g.current_token.get("warehouse_ids") or [])
    if not token_warehouse_ids:
        return _err("no_warehouse_scope", "token has no warehouse scope", 403)
    warehouse_id = token_warehouse_ids[0]

    existing = g.db.execute(
        text("SELECT so_id, so_number FROM sales_orders WHERE so_number = :sn LIMIT 1"),
        {"sn": body.so_number},
    ).fetchone()
    if existing is not None:
        return _draft_response(
            {"so_id": existing.so_id, "so_number": existing.so_number, "created": False},
            200,
        )

    skus = [ln.sku for ln in body.lines]
    item_rows = g.db.execute(
        text("SELECT sku, item_id FROM items WHERE sku = ANY(:skus)"),
        {"skus": skus},
    ).fetchall()
    item_by_sku = {r.sku: r.item_id for r in item_rows}

    so_id = g.db.execute(
        text("SELECT nextval('sales_orders_so_id_seq')")
    ).scalar()
    inserted = g.db.execute(
        text(
            """
            INSERT INTO sales_orders (
                so_id, so_number, so_barcode, status, warehouse_id,
                created_by, created_at, shipped_at, external_id,
                order_source, order_type, order_origin,
                customer_name
            ) VALUES (
                :so_id, :so_number, :so_number, 'SHIPPED', :wh_id,
                'pos', NOW(), NOW(), :ext_id,
                'reference', 'sale', 'Reference',
                :customer_name
            )
            ON CONFLICT (so_number) DO NOTHING
            RETURNING so_id
            """
        ),
        {
            "so_id":         so_id,
            "so_number":     body.so_number,
            "wh_id":         warehouse_id,
            "ext_id":        str(_uuid.uuid4()),
            "customer_name": body.customer_name,
        },
    ).fetchone()
    if inserted is None:
        peer = g.db.execute(
            text("SELECT so_id, so_number FROM sales_orders WHERE so_number = :sn"),
            {"sn": body.so_number},
        ).fetchone()
        g.db.rollback()
        if peer is None:
            return _err("reference_ingest_conflict", "could not ingest reference SO", 409)
        return _draft_response(
            {"so_id": peer.so_id, "so_number": peer.so_number, "created": False}, 200
        )

    skipped_skus = []
    line_number = 1
    for ln in body.lines:
        item_id = item_by_sku.get(ln.sku)
        if item_id is None:
            skipped_skus.append(ln.sku)
            continue
        g.db.execute(
            text(
                """
                INSERT INTO sales_order_lines (
                    so_id, item_id, quantity_ordered, quantity_allocated,
                    quantity_picked, quantity_packed, quantity_shipped,
                    line_number, status
                ) VALUES (
                    :so_id, :item_id, :qty, 0,
                    :qty, :qty, :qty,
                    :line_number, 'SHIPPED'
                )
                """
            ),
            {
                "so_id":       so_id,
                "item_id":     item_id,
                "qty":         ln.quantity,
                "line_number": line_number,
            },
        )
        line_number += 1

    write_audit_log(
        g.db,
        action_type=ACTION_POS_REFERENCE_INGEST,
        entity_type="SO",
        entity_id=so_id,
        user_id="pos",
        warehouse_id=warehouse_id,
        details={
            "so_number":    body.so_number,
            "source":       "reference",
            "skipped_skus": skipped_skus,
        },
    )

    g.db.commit()
    return _draft_response(
        {
            "so_id":        so_id,
            "so_number":    body.so_number,
            "created":      True,
            "skipped_skus": skipped_skus,
        },
        201,
    )
