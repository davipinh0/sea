import math
import uuid
from datetime import date, datetime, time, timezone
from zoneinfo import ZoneInfo

from flask import g, jsonify, request
from sqlalchemy import text

from constants import (
    PO_OPEN, PO_PARTIAL, PO_RECEIVED, PO_CLOSED, PO_ARCHIVED,
    SO_OPEN, SO_PICKED, SO_PACKED, SO_SHIPPED, SO_CANCELLED, SO_REFUNDED,
    SO_FRAUD_REVIEW, SO_WAITING_STOCK,
    TASK_PENDING, ADJ_PENDING, ADJ_APPROVED, ADJ_REASON_SHORT,
    ORDER_TYPE_BACKORDER,
    order_type_allows_fulfillment_ops,
    CANCEL_REASONS, CANCEL_REASON_OTHER, CANCEL_REASON_REFUNDED,
    COMPANY_TIMEZONE,
    ACTION_PICK,
    ACTION_PO_STATUS_CHANGED,
    ACTION_PO_LINE_ADDED,
    ACTION_PO_LINE_UPDATED,
    ACTION_PO_LINE_REMOVED,
    ACTION_SO_ADDRESS_EDITED,
    ACTION_SO_FRAUD_CLEARED,
    ACTION_SO_MEMO_EDITED,
    ACTION_SO_HEADER_EDITED,
    ACTION_SO_LINE_ADDED,
    ACTION_SO_LINE_UPDATED,
    ACTION_SO_LINE_REMOVED,
    ACTION_SO_SOURCE_SYSTEM_REASSIGNED,
    ACTION_SO_ALLOCATION_RELEASED,
    ACTION_PARTIAL_FULFILL,
    ACTION_BACKORDER_CANCELLED,
    OVERRIDE_SO_FULL_EDIT,
    ROLE_ADMIN,
)
from middleware.auth_middleware import (
    check_warehouse_access,
    has_override,
    require_admin_or_page_permission,
    require_auth,
    require_justified_change,
    require_role,
    require_step_up,
)
from middleware.db import with_db
from routes.admin import admin_bp
from schemas.purchase_orders import (
    AddPOLineRequest,
    CreatePurchaseOrderRequest,
    UpdatePOLineRequest,
    UpdatePurchaseOrderRequest,
)
from schemas.sales_orders import (
    ADDRESS_FIELD_NAMES,
    AddSalesOrderLineRequest,
    AdminPickRequest,
    CancelBackorderRequest,
    CreateSalesOrderRequest,
    MarkSalesOrdersPrintedRequest,
    PartialFulfillRequest,
    RevertSalesOrderStatusRequest,
    UpdateSalesOrderAddressRequest,
    UpdateLineAllocationRequest,
    UpdateSalesOrderLineRequest,
    UpdateSalesOrderMemoRequest,
    UpdateSalesOrderRequest,
    CreateRmaRequest,
    ReceiveRmaRequest,
)
from services.audit_service import write_audit_log
from services.events_service import (
    emit_event,
    get_user_external_id,
    resolve_source_external_id,
)
from services.sales_order_service import (
    AdminPickError,
    CancelNotAllowed,
    ReturnVoidNotAllowed,
    RevertNotAllowed,
    cancel_sales_order as _cancel_so,
    maybe_promote_so_to_picked,
    record_admin_pick,
    revert_sales_order_status as _revert_so_status,
    create_rma as _create_rma,
    receive_rma as _receive_rma,
    void_return_order as _void_return,
)
from services.receiving_service import (
    UnreceiveError,
    record_unreceive,
    recompute_po_status,
)
from services.shipping_service import (
    AdminShipError,
    carrier_from_ship_method,
    record_admin_ship,
    record_ship,
)
from services.webhook_dispatcher.backorder_notifier import (
    dispatch_backorder_notification,
)
from utils.validation import validate_body


_UNRECEIVE_MESSAGES = {
    "not_found": "Recebimento não encontrado (pode já ter sido estornado).",
    "insufficient_available": (
        "Não é possível estornar: o material deste recebimento não está mais disponível "
        "no local onde foi recebido (foi armazenado em outro local, reservado ou retirado)."
    ),
    "not_a_po_receipt": "Este recebimento não pertence a uma ordem e não pode ser estornado aqui.",
}


@admin_bp.route("/purchase-orders", methods=["GET"])
@require_auth
@require_admin_or_page_permission("purchase-orders")
@with_db
def list_purchase_orders():
    page = request.args.get("page", 1, type=int)
    per_page = min(request.args.get("per_page", 50, type=int), 1000)

    where_clauses, params = [], {}
    status = request.args.get("status")
    warehouse_id = request.args.get("warehouse_id", type=int)
    search = (request.args.get("q") or "").strip()
    include_archived = request.args.get("include_archived", "false").lower() == "true"
    if status:
        where_clauses.append("status = :status")
        params["status"] = status
    elif not include_archived:
        where_clauses.append("status <> :archived")
        params["archived"] = PO_ARCHIVED
    if warehouse_id:
        where_clauses.append("warehouse_id = :wid")
        params["wid"] = warehouse_id
    order_type = request.args.get("order_type")
    if order_type:
        where_clauses.append("order_type = :order_type")
        params["order_type"] = order_type
    if search:
        where_clauses.append("(po_number ILIKE :q OR vendor_name ILIKE :q)")
        params["q"] = f"%{search}%"

    where_sql = ("WHERE " + " AND ".join(where_clauses)) if where_clauses else ""
    total = g.db.execute(text(f"SELECT COUNT(*) FROM purchase_orders {where_sql}"), params).scalar()
    pages = max(1, math.ceil(total / per_page))

    params["limit"] = per_page
    params["offset"] = (page - 1) * per_page
    rows = g.db.execute(
        text(f"""
            SELECT po_id, po_number, po_barcode, vendor_name, status, expected_date,
                   warehouse_id, notes, created_at, received_at, created_by, order_type,
                   sea_document,
                   (SELECT array_agg(DISTINCT i.destino ORDER BY i.destino)
                      FROM purchase_order_lines dl JOIN items i ON i.item_id = dl.item_id
                     WHERE dl.po_id = purchase_orders.po_id) AS destinos,
                   -- Ordens (PM11/PM12) dos materiais de ordem da OT, para a coluna "Ordem".
                   (SELECT array_agg(DISTINCT COALESCE(ol.service_order_number,
                                                       purchase_orders.service_order_number)
                                     ORDER BY COALESCE(ol.service_order_number,
                                                       purchase_orders.service_order_number))
                      FROM purchase_order_lines ol JOIN items oi ON oi.item_id = ol.item_id
                     WHERE ol.po_id = purchase_orders.po_id AND oi.destino = 'ORDEM'
                       AND COALESCE(ol.service_order_number,
                                    purchase_orders.service_order_number) IS NOT NULL) AS ordens
            FROM purchase_orders {where_sql} ORDER BY po_id DESC LIMIT :limit OFFSET :offset
        """),
        params,
    ).fetchall()

    return jsonify({
        "purchase_orders": [
            {"po_id": r.po_id, "po_number": r.po_number, "po_barcode": r.po_barcode,
             "vendor_name": r.vendor_name, "status": r.status,
             "expected_date": r.expected_date.isoformat() if r.expected_date else None,
             "warehouse_id": r.warehouse_id, "notes": r.notes,
             "created_at": r.created_at.isoformat() if r.created_at else None,
             "received_at": r.received_at.isoformat() if r.received_at else None,
             "created_by": r.created_by, "order_type": r.order_type,
             "sea_document": r.sea_document, "destinos": list(r.destinos or []),
             "ordens": list(r.ordens or [])}
            for r in rows
        ],
        "total": total, "page": page, "per_page": per_page, "pages": pages,
    })


@admin_bp.route("/purchase-orders/<int:po_id>", methods=["GET"])
@require_auth
@require_admin_or_page_permission("purchase-orders")
@with_db
def get_purchase_order(po_id):
    po = g.db.execute(
        text("SELECT po_id, po_number, po_barcode, vendor_name, vendor_id, status, expected_date, warehouse_id, notes, created_at, received_at, created_by, order_type, sea_document FROM purchase_orders WHERE po_id = :pid"),
        {"pid": po_id},
    ).fetchone()
    if not po:
        return jsonify({"error": "Pedido de compra não encontrado"}), 404

    lines = g.db.execute(
        text("""
            SELECT pol.po_line_id, pol.line_number, pol.item_id, i.sku, i.item_name,
                   pol.quantity_ordered, pol.quantity_received, pol.unit_cost, pol.status
            FROM purchase_order_lines pol JOIN items i ON i.item_id = pol.item_id
            WHERE pol.po_id = :pid ORDER BY pol.line_number
        """),
        {"pid": po_id},
    ).fetchall()

    return jsonify({
        "purchase_order": {
            "po_id": po.po_id, "po_number": po.po_number, "po_barcode": po.po_barcode,
            "vendor_name": po.vendor_name, "status": po.status,
            "expected_date": po.expected_date.isoformat() if po.expected_date else None,
            "warehouse_id": po.warehouse_id, "notes": po.notes,
            "created_at": po.created_at.isoformat() if po.created_at else None,
            "received_at": po.received_at.isoformat() if po.received_at else None,
            "created_by": po.created_by, "order_type": po.order_type,
            "sea_document": po.sea_document,
        },
        "lines": [
            {"po_line_id": l.po_line_id, "line_number": l.line_number, "item_id": l.item_id,
             "sku": l.sku, "item_name": l.item_name,
             "quantity_ordered": l.quantity_ordered, "quantity_received": l.quantity_received,
             "unit_cost": float(l.unit_cost) if l.unit_cost else None, "status": l.status}
            for l in lines
        ],
    })


@admin_bp.route("/purchase-orders", methods=["POST"])
@require_auth
@require_role("ADMIN")
@validate_body(CreatePurchaseOrderRequest)
@with_db
def create_purchase_order(validated):
    data = validated.model_dump()

    dup = g.db.execute(text("SELECT 1 FROM purchase_orders WHERE po_number = :pn"), {"pn": data["po_number"]}).fetchone()
    if dup:
        return jsonify({"error": f"po_number duplicado: {data['po_number']}"}), 400

    for line in data["lines"]:
        item = g.db.execute(text("SELECT 1 FROM items WHERE item_id = :iid"), {"iid": line["item_id"]}).fetchone()
        if not item:
            return jsonify({"error": f"Material {line['item_id']} não encontrado"}), 400

    result = g.db.execute(
        text("""
            INSERT INTO purchase_orders (po_number, po_barcode, vendor_name, expected_date, warehouse_id, notes, created_by, status, order_type, sea_document, external_id)
            VALUES (:pn, :pb, :vendor, :exp_date, :wid, :notes, :created_by, :status, :order_type, :sea_document, :ext_id)
            RETURNING po_id
        """),
        {
            "pn": data["po_number"], "pb": data.get("po_barcode", data["po_number"]),
            "vendor": data.get("vendor_name"), "exp_date": data.get("expected_date"),
            "wid": data["warehouse_id"], "notes": data.get("notes"),
            "created_by": g.current_user["username"], "status": PO_OPEN,
            "order_type": data.get("order_type"),
            "sea_document": "OT" if data.get("order_type") else None,
            "ext_id": str(uuid.uuid4()),
        },
    )
    po_id = result.fetchone()[0]

    for line in data["lines"]:
        g.db.execute(
            text("INSERT INTO purchase_order_lines (po_id, item_id, quantity_ordered, unit_cost, line_number) VALUES (:pid, :iid, :qty, :cost, :ln)"),
            {"pid": po_id, "iid": line["item_id"], "qty": line["quantity_ordered"],
             "cost": float(line["unit_cost"]) if line.get("unit_cost") is not None else None,
             "ln": line.get("line_number") or 1},
        )

    g.db.commit()

    outer_db = g.db
    response = get_purchase_order(po_id)
    g.db = outer_db
    return response


PO_STATUS_VALUES = {PO_OPEN, PO_PARTIAL, PO_RECEIVED, PO_CLOSED, PO_ARCHIVED}
PO_EDIT_BLOCKED_STATUSES = {PO_CLOSED, PO_ARCHIVED}


def _emit_po_edit(db, *, po_id, po_external_id, po_number, warehouse_id,
                  status, changes, username):
    if not changes:
        return
    po_source_external_id = (
        resolve_source_external_id(db, "purchase_order", po_external_id)
        or str(po_external_id)
    )
    emit_event(
        db,
        event_type="purchaseorderedit.completed",
        event_version=1,
        aggregate_type="purchase_order",
        aggregate_id=po_id,
        aggregate_external_id=po_external_id,
        warehouse_id=warehouse_id,
        source_txn_id=g.source_txn_id,
        payload={
            "purchase_order_external_id": po_source_external_id,
            "po_number": po_number,
            "status": status,
            "changes": changes,
            "edited_by_user_external_id": get_user_external_id(db, username),
            "edited_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        },
    )


@admin_bp.route("/purchase-orders/<int:po_id>", methods=["PUT"])
@require_auth
@require_admin_or_page_permission("purchase-orders")
@require_justified_change
@validate_body(UpdatePurchaseOrderRequest)
@with_db
def update_purchase_order(po_id, validated):
    data = validated.model_dump(exclude_unset=True)

    po = g.db.execute(
        text(
            "SELECT po_id, po_number, po_barcode, vendor_name, expected_date, "
            "notes, external_id, status, warehouse_id, order_type "
            "FROM purchase_orders WHERE po_id = :pid"
        ),
        {"pid": po_id},
    ).fetchone()
    if not po:
        return jsonify({"error": "Pedido de compra não encontrado"}), 404

    new_status = data.get("status")
    if new_status is not None:
        if new_status not in PO_STATUS_VALUES:
            return jsonify({"error": f"Status inválido: {new_status}"}), 400
        if new_status == PO_ARCHIVED and po.status != PO_CLOSED:
            return jsonify({
                "error": "O PC precisa estar FECHADO antes de ser ARQUIVADO",
            }), 400

    HEADER_FIELDS = {"po_number", "po_barcode", "vendor_name", "expected_date", "notes", "order_type"}
    header_data = {k: v for k, v in data.items() if k in HEADER_FIELDS}
    if header_data and po.status in PO_EDIT_BLOCKED_STATUSES:
        return jsonify({
            "error": f"Não é permitido editar o cabeçalho enquanto o PC está {po.status}",
        }), 400

    set_fragments, params = [], {"pid": po_id}
    for col, val in header_data.items():
        set_fragments.append(f"{col} = :{col}")
        params[col] = val
    if header_data.get("order_type"):
        set_fragments.append("sea_document = COALESCE(sea_document, 'OT')")
    if new_status is not None and new_status != po.status:
        set_fragments.append("status = :status")
        params["status"] = new_status

    if not set_fragments:
        return jsonify({"error": "Nenhum campo válido informado"}), 400

    g.db.execute(
        text(f"UPDATE purchase_orders SET {', '.join(set_fragments)} WHERE po_id = :pid"),
        params,
    )

    if new_status is not None and new_status != po.status:
        write_audit_log(
            g.db,
            ACTION_PO_STATUS_CHANGED,
            "PO",
            po_id,
            g.current_user["user_id"],
            po.warehouse_id,
            details={"old_status": po.status, "new_status": new_status},
        )

    status_changed = new_status is not None and new_status != po.status
    changes = [
        {
            "field": field,
            "old_value": str(getattr(po, field)) if getattr(po, field) is not None else None,
            "new_value": str(val) if val is not None else None,
        }
        for field, val in header_data.items()
        if val != getattr(po, field)
    ]
    if status_changed:
        changes.append({
            "field": "status",
            "old_value": po.status,
            "new_value": new_status,
        })
    _emit_po_edit(
        g.db,
        po_id=po_id,
        po_external_id=po.external_id,
        po_number=po.po_number,
        warehouse_id=po.warehouse_id,
        status=new_status if status_changed else po.status,
        changes=changes,
        username=g.current_user["username"],
    )

    g.db.commit()

    row = g.db.execute(
        text("SELECT po_id, po_number, po_barcode, vendor_name, status, expected_date, warehouse_id, notes, created_at, order_type FROM purchase_orders WHERE po_id = :pid"),
        {"pid": po_id},
    ).fetchone()
    return jsonify({
        "po_id": row.po_id, "po_number": row.po_number, "po_barcode": row.po_barcode,
        "vendor_name": row.vendor_name, "status": row.status, "order_type": row.order_type,
        "expected_date": row.expected_date.isoformat() if row.expected_date else None,
        "warehouse_id": row.warehouse_id, "notes": row.notes,
        "created_at": row.created_at.isoformat() if row.created_at else None,
    })


@admin_bp.route("/purchase-orders/<int:po_id>/lines", methods=["POST"])
@require_auth
@require_role("ADMIN")
@validate_body(AddPOLineRequest)
@with_db
def add_purchase_order_line(po_id, validated):
    data = validated.model_dump()

    po = g.db.execute(
        text("SELECT po_id, po_number, external_id, status, warehouse_id FROM purchase_orders WHERE po_id = :pid"),
        {"pid": po_id},
    ).fetchone()
    if not po:
        return jsonify({"error": "Pedido de compra não encontrado"}), 404
    if po.status in PO_EDIT_BLOCKED_STATUSES:
        return jsonify({
            "error": f"Não é possível adicionar linhas enquanto o PC está {po.status}",
        }), 400

    item = g.db.execute(
        text("SELECT item_id, sku FROM items WHERE item_id = :iid"),
        {"iid": data["item_id"]},
    ).fetchone()
    if not item:
        return jsonify({"error": f"Material {data['item_id']} não encontrado"}), 400

    dup = g.db.execute(
        text("SELECT 1 FROM purchase_order_lines WHERE po_id = :pid AND item_id = :iid"),
        {"pid": po_id, "iid": data["item_id"]},
    ).fetchone()
    if dup:
        return jsonify({"error": f"O material {item.sku} já está neste PC"}), 400

    next_ln = g.db.execute(
        text("SELECT COALESCE(MAX(line_number), 0) + 1 FROM purchase_order_lines WHERE po_id = :pid"),
        {"pid": po_id},
    ).scalar()

    result = g.db.execute(
        text(
            """
            INSERT INTO purchase_order_lines
                (po_id, item_id, quantity_ordered, unit_cost, line_number)
            VALUES (:pid, :iid, :qty, :cost, :ln)
            RETURNING po_line_id
            """
        ),
        {
            "pid": po_id, "iid": data["item_id"],
            "qty": data["quantity_ordered"],
            "cost": float(data["unit_cost"]) if data.get("unit_cost") is not None else None,
            "ln": next_ln,
        },
    )
    po_line_id = result.fetchone()[0]

    write_audit_log(
        g.db,
        ACTION_PO_LINE_ADDED,
        "PO_LINE",
        po_line_id,
        g.current_user["user_id"],
        po.warehouse_id,
        details={
            "po_id": po_id, "sku": item.sku,
            "quantity_ordered": data["quantity_ordered"],
        },
    )

    new_po_status = recompute_po_status(g.db, po_id)
    _emit_po_edit(
        g.db,
        po_id=po_id,
        po_external_id=po.external_id,
        po_number=po.po_number,
        warehouse_id=po.warehouse_id,
        status=new_po_status,
        changes=[{
            "field": f"line[{item.sku}]",
            "old_value": None,
            "new_value": str(data["quantity_ordered"]),
        }],
        username=g.current_user["username"],
    )
    g.db.commit()

    return jsonify({
        "po_line_id": po_line_id,
        "po_id": po_id,
        "item_id": data["item_id"],
        "sku": item.sku,
        "quantity_ordered": data["quantity_ordered"],
        "quantity_received": 0,
        "line_number": next_ln,
        "po_status": new_po_status,
    }), 201


@admin_bp.route("/purchase-orders/<int:po_id>/lines/<int:po_line_id>", methods=["PATCH"])
@require_auth
@require_admin_or_page_permission("purchase-orders")
@require_justified_change
@validate_body(UpdatePOLineRequest)
@with_db
def update_purchase_order_line(po_id, po_line_id, validated):
    data = validated.model_dump()

    po = g.db.execute(
        text("SELECT po_id, po_number, external_id, status, warehouse_id FROM purchase_orders WHERE po_id = :pid"),
        {"pid": po_id},
    ).fetchone()
    if not po:
        return jsonify({"error": "Pedido de compra não encontrado"}), 404
    if po.status in PO_EDIT_BLOCKED_STATUSES:
        return jsonify({
            "error": f"Não é possível editar linhas enquanto o PC está {po.status}",
        }), 400

    line = g.db.execute(
        text(
            """
            SELECT pol.po_line_id, pol.quantity_ordered, pol.quantity_received, i.sku
            FROM purchase_order_lines pol JOIN items i ON i.item_id = pol.item_id
            WHERE pol.po_line_id = :plid AND pol.po_id = :pid
            """
        ),
        {"plid": po_line_id, "pid": po_id},
    ).fetchone()
    if not line:
        return jsonify({"error": "Linha não encontrada"}), 404

    new_qty = data["quantity_ordered"]
    if new_qty < line.quantity_received:
        return jsonify({
            "error": (
                f"quantity_ordered ({new_qty}) não pode ser menor que quantity_received ({line.quantity_received})"
            ),
        }), 400

    g.db.execute(
        text("UPDATE purchase_order_lines SET quantity_ordered = :qty WHERE po_line_id = :plid"),
        {"qty": new_qty, "plid": po_line_id},
    )

    new_po_status = recompute_po_status(g.db, po_id)
    new_line_status = g.db.execute(
        text("SELECT status FROM purchase_order_lines WHERE po_line_id = :plid"),
        {"plid": po_line_id},
    ).scalar()

    write_audit_log(
        g.db,
        ACTION_PO_LINE_UPDATED,
        "PO_LINE",
        po_line_id,
        g.current_user["user_id"],
        po.warehouse_id,
        details={
            "po_id": po_id, "sku": line.sku,
            "old_quantity_ordered": line.quantity_ordered,
            "new_quantity_ordered": new_qty,
        },
    )

    changes = []
    if new_qty != line.quantity_ordered:
        changes.append({
            "field": f"line[{line.sku}].quantity_ordered",
            "old_value": str(line.quantity_ordered),
            "new_value": str(new_qty),
        })
    _emit_po_edit(
        g.db,
        po_id=po_id,
        po_external_id=po.external_id,
        po_number=po.po_number,
        warehouse_id=po.warehouse_id,
        status=new_po_status,
        changes=changes,
        username=g.current_user["username"],
    )

    g.db.commit()
    return jsonify({
        "po_line_id": po_line_id,
        "quantity_ordered": new_qty,
        "line_status": new_line_status,
        "po_status": new_po_status,
    })


@admin_bp.route("/purchase-orders/<int:po_id>/lines/<int:po_line_id>", methods=["DELETE"])
@require_auth
@require_admin_or_page_permission("purchase-orders")
@require_justified_change
@with_db
def delete_purchase_order_line(po_id, po_line_id):
    po = g.db.execute(
        text("SELECT po_id, po_number, external_id, status, warehouse_id FROM purchase_orders WHERE po_id = :pid"),
        {"pid": po_id},
    ).fetchone()
    if not po:
        return jsonify({"error": "Pedido de compra não encontrado"}), 404
    if po.status in PO_EDIT_BLOCKED_STATUSES:
        return jsonify({
            "error": f"Não é possível remover linhas enquanto o PC está {po.status}",
        }), 400

    line = g.db.execute(
        text(
            """
            SELECT pol.po_line_id, pol.quantity_ordered, pol.quantity_received, i.sku
            FROM purchase_order_lines pol JOIN items i ON i.item_id = pol.item_id
            WHERE pol.po_line_id = :plid AND pol.po_id = :pid
            """
        ),
        {"plid": po_line_id, "pid": po_id},
    ).fetchone()
    if not line:
        return jsonify({"error": "Linha não encontrada"}), 404

    if line.quantity_received > 0:
        return jsonify({
            "error": (
                f"A linha tem {line.quantity_received} unidades recebidas; estorne os recebimentos antes de excluir a linha"
            ),
        }), 400

    g.db.execute(
        text("DELETE FROM purchase_order_lines WHERE po_line_id = :plid"),
        {"plid": po_line_id},
    )

    write_audit_log(
        g.db,
        ACTION_PO_LINE_REMOVED,
        "PO_LINE",
        po_line_id,
        g.current_user["user_id"],
        po.warehouse_id,
        details={
            "po_id": po_id, "sku": line.sku,
            "quantity_ordered": line.quantity_ordered,
        },
    )

    new_po_status = recompute_po_status(g.db, po_id)
    _emit_po_edit(
        g.db,
        po_id=po_id,
        po_external_id=po.external_id,
        po_number=po.po_number,
        warehouse_id=po.warehouse_id,
        status=new_po_status,
        changes=[{
            "field": f"line[{line.sku}]",
            "old_value": str(line.quantity_ordered),
            "new_value": None,
        }],
        username=g.current_user["username"],
    )
    g.db.commit()
    return jsonify({"po_line_id": po_line_id, "deleted": True, "po_status": new_po_status})


@admin_bp.route("/purchase-orders/<int:po_id>/close", methods=["POST"])
@require_auth
@require_admin_or_page_permission("purchase-orders")
@with_db
def close_purchase_order(po_id):
    po = g.db.execute(
        text("SELECT po_id, status FROM purchase_orders WHERE po_id = :pid"),
        {"pid": po_id},
    ).fetchone()
    if not po:
        return jsonify({"error": "Pedido de compra não encontrado"}), 404
    if po.status == PO_CLOSED:
        return jsonify({"error": "O pedido de compra já está FECHADO"}), 409

    g.db.execute(
        text("UPDATE purchase_orders SET status = :status WHERE po_id = :pid"),
        {"pid": po_id, "status": PO_CLOSED},
    )
    g.db.commit()
    return jsonify({"message": "Pedido de compra fechado", "status": PO_CLOSED})


@admin_bp.route("/purchase-orders/<int:po_id>/reopen", methods=["POST"])
@require_auth
@require_admin_or_page_permission("purchase-orders")
@with_db
def reopen_purchase_order(po_id):
    po = g.db.execute(
        text("SELECT po_id, status FROM purchase_orders WHERE po_id = :pid"),
        {"pid": po_id},
    ).fetchone()
    if not po:
        return jsonify({"error": "Pedido de compra não encontrado"}), 404
    if po.status != PO_CLOSED:
        return jsonify({
            "error": f"Só pedidos de compra FECHADOS podem ser reabertos. Status atual: {po.status}"
        }), 409

    g.db.execute(
        text("UPDATE purchase_orders SET status = :status WHERE po_id = :pid"),
        {"pid": po_id, "status": PO_OPEN},
    )
    g.db.commit()
    return jsonify({"message": "Pedido de compra reaberto", "status": PO_OPEN})


@admin_bp.route("/purchase-orders/<int:po_id>/receipts", methods=["GET"])
@require_auth
@require_admin_or_page_permission("receiving")
@with_db
def list_po_receipts(po_id):
    rows = g.db.execute(
        text(
            """
            SELECT r.receipt_id, r.po_line_id, r.item_id, r.quantity_received,
                   r.bin_id, r.warehouse_id, r.received_by, r.received_at,
                   r.lot_number, r.serial_number, r.notes, r.external_id,
                   i.sku, i.item_name,
                   b.bin_code,
                   pol.line_number
              FROM item_receipts r
              JOIN items i  ON i.item_id  = r.item_id
              JOIN bins  b  ON b.bin_id   = r.bin_id
              LEFT JOIN purchase_order_lines pol
                ON pol.po_line_id = r.po_line_id
             WHERE r.po_id = :pid
             ORDER BY r.received_at DESC, r.receipt_id DESC
            """
        ),
        {"pid": po_id},
    ).fetchall()
    return jsonify({
        "po_id": po_id,
        "receipts": [
            {
                "receipt_id": r.receipt_id,
                "po_line_id": r.po_line_id,
                "line_number": r.line_number,
                "item_id": r.item_id,
                "sku": r.sku,
                "item_name": r.item_name,
                "quantity_received": r.quantity_received,
                "bin_id": r.bin_id,
                "bin_code": r.bin_code,
                "warehouse_id": r.warehouse_id,
                "received_by": r.received_by,
                "received_at": r.received_at.isoformat() if r.received_at else None,
                "lot_number": r.lot_number,
                "serial_number": r.serial_number,
                "notes": r.notes,
                "external_id": str(r.external_id),
            }
            for r in rows
        ],
    })


@admin_bp.route("/receipts/<int:receipt_id>/unreceive", methods=["POST"])
@require_auth
@require_step_up("recebimento")
@require_admin_or_page_permission("receiving")
@with_db
def unreceive_receipt(receipt_id):
    body = request.get_json(silent=True) or {}
    reason = body.get("reason")
    if reason is not None and not isinstance(reason, str):
        return jsonify({"error": "o motivo deve ser um texto"}), 422
    if reason and len(reason) > 500:
        return jsonify({"error": "o motivo deve ter no máximo 500 caracteres"}), 422

    try:
        result = record_unreceive(
            g.db,
            receipt_id=receipt_id,
            username=g.current_user["username"],
            reason=reason,
        )
    except UnreceiveError as exc:
        if exc.kind == "not_found":
            status_code = 404
        elif exc.kind == "insufficient_available":
            status_code = 409
        else:
            status_code = 422
        return jsonify({
            "error": _UNRECEIVE_MESSAGES.get(exc.kind, "Não foi possível estornar o recebimento."),
            "user_facing": True,
            "detail": str(exc),
            "kind": exc.kind,
            **exc.context,
        }), status_code

    g.db.commit()
    return jsonify({
        "message": "Recebimento estornado",
        **result,
    })


@admin_bp.route("/source-systems", methods=["GET"])
@require_auth
@require_admin_or_page_permission("sales-orders")
@with_db
def list_source_systems():
    rows = g.db.execute(
        text(
            "SELECT source_system, kind "
            "  FROM inbound_source_systems_allowlist "
            " ORDER BY source_system"
        )
    ).fetchall()
    return jsonify({
        "source_systems": [
            {"source_system": r.source_system, "kind": r.kind}
            for r in rows
        ],
    })


@admin_bp.route("/sales-orders", methods=["GET"])
@require_auth
@require_admin_or_page_permission("sales-orders")
@with_db
def list_sales_orders():
    page = request.args.get("page", 1, type=int)
    per_page = min(request.args.get("per_page", 50, type=int), 1000)

    where_clauses, params = [], {}
    where_clauses.append("so.voided_at IS NULL")
    status = request.args.get("status")
    warehouse_id = request.args.get("warehouse_id", type=int)
    order_type = request.args.get("order_type")
    exclude_post_fulfillment = (
        request.args.get("exclude_post_fulfillment", "false").lower() == "true"
    )
    search = (request.args.get("q") or "").strip()
    hide_printed = request.args.get("hide_printed", "false").lower() == "true"
    include_primary_bin = request.args.get("include_primary_bin", "false").lower() == "true"
    include_line_count = request.args.get("include_line_count", "false").lower() == "true"
    local_pickup = request.args.get("local_pickup", "false").lower() == "true"
    if status:
        statuses = [s.strip() for s in status.split(",") if s.strip()]
        if len(statuses) == 1:
            where_clauses.append("so.status = :status")
            params["status"] = statuses[0]
        elif statuses:
            keys = []
            for i, s in enumerate(statuses):
                k = f"status_{i}"
                keys.append(f":{k}")
                params[k] = s
            where_clauses.append(f"so.status IN ({', '.join(keys)})")
    if warehouse_id:
        where_clauses.append("so.warehouse_id = :wid")
        params["wid"] = warehouse_id
    if order_type:
        where_clauses.append("so.order_type = :order_type")
        params["order_type"] = order_type
    elif exclude_post_fulfillment:
        where_clauses.append("so.order_type NOT IN ('return', 'refund')")
    if include_primary_bin:
        where_clauses.append("so.order_type NOT IN ('return', 'refund')")
    if hide_printed:
        where_clauses.append("so.printed_at IS NULL")
    if search:
        where_clauses.append("(so.so_number ILIKE :q OR so.customer_name ILIKE :q)")
        params["q"] = f"%{search}%"
    if local_pickup:
        where_clauses.append(
            "(so.ship_method ILIKE '%local%' OR so.ship_method ILIKE '%pickup%')"
        )

    where_sql = ("WHERE " + " AND ".join(where_clauses)) if where_clauses else ""
    total = g.db.execute(
        text(f"SELECT COUNT(*) FROM sales_orders so {where_sql}"),
        params,
    ).scalar()
    pages = max(1, math.ceil(total / per_page))

    params["limit"] = per_page
    params["offset"] = (page - 1) * per_page
    line_count_select = ""
    if include_line_count:
        line_count_select = """
            , (SELECT COUNT(*)
                 FROM sales_order_lines sol
                WHERE sol.so_id = so.so_id) AS line_count
        """
    primary_bin_select = ""
    if include_primary_bin:
        primary_bin_select = """
            , (SELECT b.bin_code
                 FROM sales_order_lines sol
                 JOIN preferred_bins pb ON pb.item_id = sol.item_id
                 JOIN bins b ON b.bin_id = pb.bin_id
                WHERE sol.so_id = so.so_id
                  AND b.warehouse_id = so.warehouse_id
                ORDER BY b.pick_sequence ASC NULLS LAST, pb.priority ASC
                LIMIT 1) AS primary_bin_code
            , (SELECT b.pick_sequence
                 FROM sales_order_lines sol
                 JOIN preferred_bins pb ON pb.item_id = sol.item_id
                 JOIN bins b ON b.bin_id = pb.bin_id
                WHERE sol.so_id = so.so_id
                  AND b.warehouse_id = so.warehouse_id
                ORDER BY b.pick_sequence ASC NULLS LAST, pb.priority ASC
                LIMIT 1) AS primary_bin_pick_sequence
        """
    rows = g.db.execute(
        text(f"""
            SELECT so.so_id, so.so_number, so.so_barcode, so.customer_name, so.customer_phone, so.customer_address,
                   so.status, so.priority, so.warehouse_id, so.order_type, so.parent_so_id,
                   so.ship_method, so.ship_address, so.order_date, so.ship_by_date, so.created_at, so.created_by,
                   so.carrier, so.tracking_number, so.shipped_at,
                   (so.shipped_at AT TIME ZONE :company_tz)::date AS shipped_date_local,
                   so.memo, so.printed_at,
                   so.billing_address_line1, so.billing_address_line2,
                   so.billing_address_city, so.billing_address_state,
                   so.billing_address_postal_code,
                   so.shipping_address_line1, so.shipping_address_line2,
                   so.shipping_address_city, so.shipping_address_state,
                   so.shipping_address_postal_code
                   {primary_bin_select}
                   {line_count_select}
            FROM sales_orders so {where_sql}
            ORDER BY so.so_id DESC LIMIT :limit OFFSET :offset
        """),
        {**params, "company_tz": COMPANY_TIMEZONE},
    ).fetchall()

    def _row_to_dict(r):
        out = {
            "so_id": r.so_id, "so_number": r.so_number, "so_barcode": r.so_barcode,
            "customer_name": r.customer_name, "customer_phone": r.customer_phone,
            "customer_address": r.customer_address,
            "status": r.status, "priority": r.priority,
            "warehouse_id": r.warehouse_id,
            "order_type": r.order_type, "parent_so_id": r.parent_so_id,
            "ship_method": r.ship_method,
            "ship_address": r.ship_address,
            "order_date": r.order_date.isoformat() if r.order_date else None,
            "ship_by_date": r.ship_by_date.isoformat() if r.ship_by_date else None,
            "created_at": r.created_at.isoformat() if r.created_at else None,
            "created_by": r.created_by,
            "carrier": r.carrier, "tracking_number": r.tracking_number,
            "shipped_at": r.shipped_at.isoformat() if r.shipped_at else None,
            "shipped_date_local": r.shipped_date_local.isoformat() if r.shipped_date_local else None,
            "memo": r.memo,
            "printed_at": r.printed_at.isoformat() if r.printed_at else None,
            "billing_address_line1": r.billing_address_line1,
            "billing_address_line2": r.billing_address_line2,
            "billing_address_city": r.billing_address_city,
            "billing_address_state": r.billing_address_state,
            "billing_address_postal_code": r.billing_address_postal_code,
            "shipping_address_line1": r.shipping_address_line1,
            "shipping_address_line2": r.shipping_address_line2,
            "shipping_address_city": r.shipping_address_city,
            "shipping_address_state": r.shipping_address_state,
            "shipping_address_postal_code": r.shipping_address_postal_code,
        }
        if include_primary_bin:
            out["primary_bin_code"] = r.primary_bin_code
            out["primary_bin_pick_sequence"] = r.primary_bin_pick_sequence
        if include_line_count:
            out["line_count"] = r.line_count
        return out

    return jsonify({
        "sales_orders": [_row_to_dict(r) for r in rows],
        "total": total, "page": page, "per_page": per_page, "pages": pages,
    })


@admin_bp.route("/sales-orders/<int:so_id>", methods=["GET"])
@require_auth
@require_admin_or_page_permission("sales-orders")
@with_db
def get_sales_order(so_id):
    so = g.db.execute(
        text("""
            SELECT so_id, so_number, so_barcode,
                   customer_name, customer_phone, customer_email, customer_address,
                   status, priority,
                   warehouse_id, ship_method, ship_address,
                   order_date, ship_by_date, created_at, picked_at, packed_at,
                   shipped_at, created_by,
                   (shipped_at AT TIME ZONE :company_tz)::date AS shipped_date_local,
                   order_total, customer_shipping_paid, memo,
                   source_system,
                   order_origin,
                   carrier, tracking_number,
                   order_type, parent_so_id,
                   (SELECT p.so_number FROM sales_orders p
                     WHERE p.so_id = sales_orders.parent_so_id) AS parent_so_number,
                   backorder_opened_at, backorder_fulfillable_at,
                   cancellation_reason,
                   billing_address_name, billing_address_line1, billing_address_line2,
                   billing_address_city, billing_address_state,
                   billing_address_postal_code, billing_address_country,
                   billing_address_phone,
                   shipping_address_name, shipping_address_line1, shipping_address_line2,
                   shipping_address_city, shipping_address_state,
                   shipping_address_postal_code, shipping_address_country,
                   shipping_address_phone
              FROM sales_orders WHERE so_id = :sid
        """),
        {"sid": so_id, "company_tz": COMPANY_TIMEZONE},
    ).fetchone()
    if not so:
        return jsonify({"error": "Pedido de venda não encontrado"}), 404

    lines = g.db.execute(
        text("""
            SELECT sol.so_line_id, sol.line_number, sol.item_id, i.sku, i.item_name,
                   sol.quantity_ordered, sol.quantity_allocated, sol.quantity_picked, sol.quantity_packed, sol.quantity_shipped, sol.quantity_received, sol.status
            FROM sales_order_lines sol JOIN items i ON i.item_id = sol.item_id
            WHERE sol.so_id = :sid ORDER BY sol.line_number
        """),
        {"sid": so_id},
    ).fetchall()

    pick_tasks = g.db.execute(
        text("""
            SELECT pt.pick_task_id, pt.so_line_id, pt.item_id, pt.bin_id,
                   pt.quantity_picked, pt.picked_at, pt.picked_by,
                   pt.status,
                   i.sku, i.item_name, b.bin_code
              FROM pick_tasks pt
              JOIN items i ON i.item_id = pt.item_id
              JOIN bins b ON b.bin_id = pt.bin_id
             WHERE pt.so_id = :sid AND pt.status = 'PICKED'
             ORDER BY pt.pick_task_id
        """),
        {"sid": so_id},
    ).fetchall()

    return jsonify({
        "sales_order": {
            "so_id": so.so_id, "so_number": so.so_number, "so_barcode": so.so_barcode,
            "customer_name": so.customer_name,
            "customer_phone": so.customer_phone,
            "customer_email": so.customer_email,
            "customer_address": so.customer_address,
            "status": so.status, "priority": so.priority,
            "warehouse_id": so.warehouse_id, "ship_method": so.ship_method, "ship_address": so.ship_address,
            "order_date": so.order_date.isoformat() if so.order_date else None,
            "ship_by_date": so.ship_by_date.isoformat() if so.ship_by_date else None,
            "created_at": so.created_at.isoformat() if so.created_at else None,
            "created_by": so.created_by,
            "order_total": str(so.order_total) if so.order_total is not None else None,
            "customer_shipping_paid": (
                str(so.customer_shipping_paid)
                if so.customer_shipping_paid is not None else None
            ),
            "memo": so.memo,
            "shipped_date_local": (
                so.shipped_date_local.isoformat() if so.shipped_date_local else None
            ),
            "source_system": so.source_system,
            "order_origin": so.order_origin,
            "carrier": so.carrier,
            "tracking_number": so.tracking_number,
            "order_type":                so.order_type,
            "parent_so_id":              so.parent_so_id,
            "parent_so_number":          so.parent_so_number,
            "backorder_opened_at":       so.backorder_opened_at.isoformat() if so.backorder_opened_at else None,
            "backorder_fulfillable_at":  so.backorder_fulfillable_at.isoformat() if so.backorder_fulfillable_at else None,
            "cancellation_reason":       so.cancellation_reason,
            **{name: getattr(so, name) for name in ADDRESS_FIELD_NAMES},
        },
        "lines": [
            {"so_line_id": l.so_line_id, "line_number": l.line_number, "item_id": l.item_id,
             "sku": l.sku, "item_name": l.item_name,
             "quantity_ordered": l.quantity_ordered, "quantity_allocated": l.quantity_allocated,
             "quantity_picked": l.quantity_picked, "quantity_packed": l.quantity_packed,
             "quantity_shipped": l.quantity_shipped, "quantity_received": l.quantity_received,
             "status": l.status}
            for l in lines
        ],
        "pick_tasks": [
            {"pick_task_id": p.pick_task_id, "so_line_id": p.so_line_id,
             "item_id": p.item_id, "sku": p.sku, "item_name": p.item_name,
             "bin_id": p.bin_id, "bin_code": p.bin_code,
             "quantity_picked": p.quantity_picked,
             "picked_at": p.picked_at.isoformat() if p.picked_at else None,
             "picked_by": p.picked_by,
             "status": p.status}
            for p in pick_tasks
        ],
    })


def _picking_ticket_branding(db):
    rows = db.execute(
        text(
            "SELECT key, value FROM app_settings WHERE key IN ("
            "'picking_ticket_company_name', 'picking_ticket_company_address', "
            "'picking_ticket_logo_url', 'picking_ticket_returns_text')"
        )
    ).fetchall()
    vals = {r.key: r.value for r in rows}
    return {
        "company_name": vals.get("picking_ticket_company_name", ""),
        "company_address": vals.get("picking_ticket_company_address", ""),
        "logo_url": vals.get("picking_ticket_logo_url", ""),
        "returns_text": vals.get("picking_ticket_returns_text", ""),
    }


_RELATED_MAX_DEPTH = 32


@admin_bp.route("/sales-orders/<int:so_id>/related", methods=["GET"])
@require_auth
@require_admin_or_page_permission("sales-orders")
@with_db
def get_sales_order_related(so_id):
    exists = g.db.execute(
        text("SELECT so_id FROM sales_orders WHERE so_id = :sid"),
        {"sid": so_id},
    ).fetchone()
    if not exists:
        return jsonify({"error": "Pedido de venda não encontrado"}), 404

    rows = g.db.execute(
        text("""
            WITH RECURSIVE ancestors AS (
                SELECT so_id, parent_so_id, 0 AS hops
                  FROM sales_orders
                 WHERE so_id = :sid
                UNION ALL
                SELECT p.so_id, p.parent_so_id, a.hops + 1
                  FROM sales_orders p
                  JOIN ancestors a ON p.so_id = a.parent_so_id
                 WHERE a.hops < :max_depth
            ),
            root AS (
                -- The topmost ancestor reached. Ordering by hops rather
                -- than filtering on parent_so_id IS NULL means a family
                -- whose walk hit the depth cap still returns the highest
                -- record found instead of nothing at all.
                SELECT so_id FROM ancestors ORDER BY hops DESC LIMIT 1
            ),
            family AS (
                SELECT so_id, 0 AS depth FROM root
                UNION ALL
                SELECT c.so_id, f.depth + 1
                  FROM sales_orders c
                  JOIN family f ON c.parent_so_id = f.so_id
                 WHERE f.depth < :max_depth
            )
            SELECT so.so_id, so.so_number, so.order_type, so.status,
                   so.warehouse_id, so.customer_name, so.parent_so_id,
                   so.created_at, so.voided_at, so.cancellation_reason,
                   f.depth
              FROM family f
              JOIN sales_orders so ON so.so_id = f.so_id
             ORDER BY f.depth, so.created_at, so.so_id
        """),
        {"sid": so_id, "max_depth": _RELATED_MAX_DEPTH},
    ).fetchall()

    family_ids = [r.so_id for r in rows]
    lines_by_so = {}
    if family_ids:
        line_rows = g.db.execute(
            text("""
                SELECT sol.so_id, sol.so_line_id, sol.line_number,
                       i.sku, i.item_name,
                       sol.quantity_ordered, sol.quantity_shipped,
                       sol.quantity_received
                  FROM sales_order_lines sol
                  JOIN items i ON i.item_id = sol.item_id
                 WHERE sol.so_id = ANY(:ids)
                 ORDER BY sol.so_id, sol.line_number
            """),
            {"ids": family_ids},
        ).fetchall()
        for lr in line_rows:
            lines_by_so.setdefault(lr.so_id, []).append({
                "so_line_id":        lr.so_line_id,
                "line_number":       lr.line_number,
                "sku":               lr.sku,
                "item_name":         lr.item_name,
                "quantity_ordered":  lr.quantity_ordered,
                "quantity_shipped":  lr.quantity_shipped,
                "quantity_received": lr.quantity_received,
            })

    return jsonify({
        "so_id": so_id,
        "related_count": max(0, len(rows) - 1),
        "records": [
            {
                "so_id":          r.so_id,
                "so_number":      r.so_number,
                "order_type":     r.order_type,
                "status":         r.status,
                "warehouse_id":   r.warehouse_id,
                "customer_name":  r.customer_name,
                "parent_so_id":   r.parent_so_id,
                "depth":          r.depth,
                "is_current":     r.so_id == so_id,
                "is_voided":      r.voided_at is not None,
                "voided_at":      r.voided_at.isoformat() if r.voided_at else None,
                "cancellation_reason": r.cancellation_reason,
                "created_at":     r.created_at.isoformat() if r.created_at else None,
                "lines":          lines_by_so.get(r.so_id, []),
            }
            for r in rows
        ],
    })


@admin_bp.route("/sales-orders/<int:so_id>/picking-ticket", methods=["GET"])
@require_auth
@require_admin_or_page_permission("picking-tickets")
@with_db
def get_picking_ticket(so_id):
    so = g.db.execute(
        text("""
            SELECT so_id, so_number, customer_name, status,
                   warehouse_id, ship_method, ship_address,
                   order_date, ship_by_date, created_at,
                   shipping_address_name, shipping_address_line1, shipping_address_line2,
                   shipping_address_city, shipping_address_state,
                   shipping_address_postal_code, shipping_address_country
              FROM sales_orders WHERE so_id = :sid
        """),
        {"sid": so_id},
    ).fetchone()
    if not so:
        return jsonify({"error": "Pedido de venda não encontrado"}), 404

    lines = g.db.execute(
        text("""
            SELECT sol.so_line_id, sol.line_number, sol.item_id,
                   i.sku, i.item_name,
                   sol.quantity_ordered, sol.quantity_shipped,
                   pref.bin_code AS preferred_bin_code
            FROM sales_order_lines sol
            JOIN items i ON i.item_id = sol.item_id
            LEFT JOIN LATERAL (
                SELECT b.bin_code
                  FROM preferred_bins pb
                  JOIN bins b ON b.bin_id = pb.bin_id
                 WHERE pb.item_id = sol.item_id
                   AND b.warehouse_id = :wid
                 ORDER BY pb.priority ASC
                 LIMIT 1
            ) pref ON TRUE
            WHERE sol.so_id = :sid
            ORDER BY sol.line_number
        """),
        {"sid": so_id, "wid": so.warehouse_id},
    ).fetchall()

    return jsonify({
        "sales_order": {
            "so_id": so.so_id, "so_number": so.so_number,
            "customer_name": so.customer_name, "status": so.status,
            "warehouse_id": so.warehouse_id, "ship_method": so.ship_method,
            "ship_address": so.ship_address,
            "order_date": so.order_date.isoformat() if so.order_date else None,
            "ship_by_date": so.ship_by_date.isoformat() if so.ship_by_date else None,
            "created_at": so.created_at.isoformat() if so.created_at else None,
            "shipping_address_name": so.shipping_address_name,
            "shipping_address_line1": so.shipping_address_line1,
            "shipping_address_line2": so.shipping_address_line2,
            "shipping_address_city": so.shipping_address_city,
            "shipping_address_state": so.shipping_address_state,
            "shipping_address_postal_code": so.shipping_address_postal_code,
            "shipping_address_country": so.shipping_address_country,
        },
        "lines": [
            {"so_line_id": l.so_line_id, "line_number": l.line_number,
             "sku": l.sku, "item_name": l.item_name,
             "quantity_ordered": l.quantity_ordered,
             "quantity_shipped": l.quantity_shipped,
             "preferred_bin_code": l.preferred_bin_code}
            for l in lines
        ],
        "branding": _picking_ticket_branding(g.db),
    })


@admin_bp.route("/sales-orders/mark-printed", methods=["POST"])
@require_auth
@require_admin_or_page_permission("picking-tickets")
@validate_body(MarkSalesOrdersPrintedRequest)
@with_db
def mark_sales_orders_printed(validated):
    so_ids = validated.so_ids
    rows = g.db.execute(
        text(
            """
            UPDATE sales_orders
               SET printed_at = NOW()
             WHERE so_id = ANY(:ids)
               AND printed_at IS NULL
            RETURNING so_id, printed_at
            """
        ),
        {"ids": so_ids},
    ).fetchall()
    g.db.commit()
    return jsonify({
        "marked": [
            {"so_id": r.so_id, "printed_at": r.printed_at.isoformat()}
            for r in rows
        ],
    })


@admin_bp.route("/sales-orders", methods=["POST"])
@require_auth
@require_admin_or_page_permission("sales-orders")
@validate_body(CreateSalesOrderRequest)
@with_db
def create_sales_order(validated):
    data = validated.model_dump()

    dup = g.db.execute(text("SELECT 1 FROM sales_orders WHERE so_number = :sn"), {"sn": data["so_number"]}).fetchone()
    if dup:
        return jsonify({"error": f"so_number duplicado: {data['so_number']}"}), 400

    for line in data["lines"]:
        item = g.db.execute(text("SELECT 1 FROM items WHERE item_id = :iid"), {"iid": line["item_id"]}).fetchone()
        if not item:
            return jsonify({"error": f"Material {line['item_id']} não encontrado"}), 400

    result = g.db.execute(
        text("""
            INSERT INTO sales_orders (so_number, so_barcode, customer_name, customer_phone, customer_email, customer_address, warehouse_id, ship_method, ship_address, ship_by_date, memo, order_origin, order_date, created_by, status, external_id)
            VALUES (:sn, :sb, :cust, :phone, :cemail, :caddr, :wid, :ship, :addr, :ship_by, :memo, :origin, NOW(), :created_by, :status, :ext_id)
            RETURNING so_id
        """),
        {
            "sn": data["so_number"], "sb": data.get("so_barcode", data["so_number"]),
            "cust": data.get("customer_name"), "phone": data.get("customer_phone"),
            "cemail": data.get("customer_email"),
            "caddr": data.get("customer_address"),
            "wid": data["warehouse_id"],
            "ship": data.get("ship_method"), "addr": data.get("ship_address"),
            "ship_by": data.get("ship_by_date"), "memo": data.get("memo"),
            "origin": data.get("order_origin"),
            "created_by": g.current_user["username"],
            "status": SO_OPEN,
            "ext_id": str(uuid.uuid4()),
        },
    )
    so_id = result.fetchone()[0]

    for line in data["lines"]:
        line_result = g.db.execute(
            text(
                "INSERT INTO sales_order_lines "
                "  (so_id, item_id, quantity_ordered, line_number) "
                "VALUES (:sid, :iid, :qty, :ln) "
                "RETURNING so_line_id"
            ),
            {"sid": so_id, "iid": line["item_id"], "qty": line["quantity_ordered"], "ln": line.get("line_number") or 1},
        )
        so_line_id = line_result.fetchone()[0]

        remaining = int(line["quantity_ordered"])
        inv_rows = g.db.execute(
            text(
                """
                SELECT inventory_id,
                       (quantity_on_hand - quantity_allocated) AS available
                  FROM inventory
                 WHERE item_id = :iid AND warehouse_id = :wid
                   AND quantity_on_hand > quantity_allocated
                 ORDER BY available DESC, inventory_id
                 FOR UPDATE
                """
            ),
            {"iid": line["item_id"], "wid": data["warehouse_id"]},
        ).fetchall()
        allocated_for_line = 0
        for inv in inv_rows:
            if remaining <= 0:
                break
            take = min(int(inv.available), remaining)
            if take <= 0:
                continue
            g.db.execute(
                text(
                    """
                    UPDATE inventory
                       SET quantity_allocated = quantity_allocated + :take,
                           updated_at         = NOW()
                     WHERE inventory_id = :iid
                    """
                ),
                {"take": take, "iid": inv.inventory_id},
            )
            allocated_for_line += take
            remaining -= take
        if allocated_for_line > 0:
            g.db.execute(
                text(
                    "UPDATE sales_order_lines "
                    "   SET quantity_allocated = :alloc "
                    " WHERE so_line_id = :sid"
                ),
                {"alloc": allocated_for_line, "sid": so_line_id},
            )

    g.db.commit()

    outer_db = g.db
    response = get_sales_order(so_id)
    g.db = outer_db
    return response


@admin_bp.route("/sales-orders/<int:so_id>", methods=["PUT"])
@require_auth
@require_admin_or_page_permission("sales-orders")
@validate_body(UpdateSalesOrderRequest)
@with_db
def update_sales_order(so_id, validated):
    data = validated.model_dump(exclude_unset=True)

    so = g.db.execute(
        text(
            "SELECT so_id, external_id, status, warehouse_id, source_system, order_origin, "
            "       so_number, so_barcode, "
            "       customer_name, customer_phone, customer_email, customer_address, "
            "       ship_method, ship_address, ship_by_date, "
            "       priority, memo, "
            "       status AS cur_status, carrier, tracking_number, shipped_at "
            "  FROM sales_orders WHERE so_id = :sid FOR UPDATE"
        ),
        {"sid": so_id},
    ).fetchone()
    if not so:
        return jsonify({"error": "Pedido de venda não encontrado"}), 404

    role = g.current_user.get("role")
    is_admin = role == ROLE_ADMIN
    has_so_override = has_override(OVERRIDE_SO_FULL_EDIT)

    if not is_admin:
        if has_so_override:
            if so.status == SO_SHIPPED:
                return jsonify({
                    "error": "Não é possível editar um pedido EXPEDIDO; anule a expedição primeiro",
                    "current_status": so.status,
                }), 403
        elif so.status != SO_OPEN:
            return jsonify({
                "error": "sem a permissão so-full-edit, não administradores só podem editar pedidos de venda ABERTOS",
                "current_status": so.status,
            }), 403

    if "source_system" in data and not (is_admin or has_so_override):
        return jsonify({
            "error": "reatribuir source_system exige ADMIN ou a permissão so-full-edit",
        }), 403

    ALLOWED_FIELDS = {
        "so_number", "so_barcode",
        "customer_name", "customer_phone", "customer_email", "customer_address",
        "ship_method", "ship_address", "ship_by_date",
        "priority", "memo", "source_system",
        "status", "carrier", "tracking_number", "shipped_at",
        "order_origin",
    }
    is_ship_transition = (
        data.get("status") == SO_SHIPPED and so.status != SO_SHIPPED
    )
    SHIP_OWNED = {"status", "carrier", "tracking_number", "shipped_at"}

    ship_tracking = data["tracking_number"] if "tracking_number" in data else so.tracking_number
    ship_method = data["ship_method"] if "ship_method" in data else so.ship_method
    explicit_carrier = data["carrier"] if "carrier" in data else so.carrier
    ship_carrier = (
        explicit_carrier
        if (explicit_carrier and explicit_carrier.strip())
        else carrier_from_ship_method(ship_method)
    )
    if is_ship_transition:
        if so.status not in (SO_PICKED, SO_PACKED):
            return jsonify({
                "error": "Só é possível expedir um pedido SEPARADO ou EMBALADO",
                "current_status": so.status,
            }), 422
        is_local_pickup = bool(
            ship_method and "pickup" in ship_method.lower()
        )
        if not (ship_tracking and ship_tracking.strip()) and not is_local_pickup:
            return jsonify({
                "error": (
                    "tracking_number é obrigatório para expedir, a menos que ship_method indique retirada no local"
                ),
            }), 422

    fields, params, edits = [], {"sid": so_id}, []
    for col in ALLOWED_FIELDS:
        if col not in data:
            continue
        if col == "shipped_at":
            continue
        new_value = data[col]
        if col == "source_system" and new_value == "":
            new_value = None
        old_value = getattr(so, col)
        if old_value == new_value:
            continue
        edits.append((col, old_value, new_value))
        if is_ship_transition and col in SHIP_OWNED:
            continue
        fields.append(f"{col} = :{col}")
        params[col] = new_value

    shipped_at_override = None
    if "shipped_at" in data:
        raw = (data["shipped_at"] or "").strip()
        old_local = (
            so.shipped_at.astimezone(ZoneInfo(COMPANY_TIMEZONE)).date().isoformat()
            if so.shipped_at else ""
        )
        if raw != old_local:
            edits.append(("shipped_at", so.shipped_at, raw or None))
            if is_ship_transition:
                if raw:
                    shipped_at_override = datetime.combine(
                        date.fromisoformat(raw),
                        time(12, 0),
                        tzinfo=ZoneInfo(COMPANY_TIMEZONE),
                    ).astimezone(timezone.utc)
            elif raw:
                fields.append(
                    "shipped_at = (CAST(:shipped_date AS date) + time '12:00') "
                    "AT TIME ZONE :company_tz"
                )
                params["shipped_date"] = raw
                params["company_tz"] = COMPANY_TIMEZONE
            else:
                fields.append("shipped_at = NULL")

    if not edits:
        return jsonify({"unchanged": True}), 200

    username = g.current_user["username"]

    if is_ship_transition:
        try:
            record_ship(
                g.db,
                so_id=so_id,
                so_number=so.so_number,
                so_external_id=so.external_id,
                warehouse_id=so.warehouse_id,
                tracking_number=ship_tracking,
                carrier=ship_carrier,
                ship_method=ship_method,
                username=username,
                source_txn_id=g.source_txn_id,
                pre_ship_status=so.status,
                shipped_at_override=shipped_at_override,
                audit_details_extra={"via": "admin_so_edit"},
            )
        except ValueError as e:
            g.db.rollback()
            return jsonify({"error": str(e)}), 422

    if fields:
        g.db.execute(
            text(f"UPDATE sales_orders SET {', '.join(fields)} WHERE so_id = :sid"),
            params,
        )

    user_id = g.current_user["user_id"]
    for field_changed, old_value, new_value in edits:
        if is_ship_transition and field_changed in SHIP_OWNED:
            continue
        action = (
            ACTION_SO_SOURCE_SYSTEM_REASSIGNED
            if field_changed == "source_system"
            else ACTION_SO_HEADER_EDITED
        )
        write_audit_log(
            g.db,
            action_type=action,
            entity_type="SO",
            entity_id=so_id,
            user_id=user_id,
            warehouse_id=so.warehouse_id,
            details={
                "field_changed": field_changed,
                "old_value": str(old_value) if old_value is not None else None,
                "new_value": str(new_value) if new_value is not None else None,
            },
        )

    final_status = SO_SHIPPED if is_ship_transition else (data.get("status") or so.status)
    so_source_external_id = (
        resolve_source_external_id(g.db, "sales_order", so.external_id)
        or str(so.external_id)
    )
    emit_event(
        g.db,
        event_type="salesorderedit.completed",
        event_version=1,
        aggregate_type="sales_order",
        aggregate_id=so_id,
        aggregate_external_id=so.external_id,
        warehouse_id=so.warehouse_id,
        source_txn_id=g.source_txn_id,
        payload={
            "sales_order_external_id": so_source_external_id,
            "so_number": so.so_number,
            "status": final_status,
            "changes": [
                {
                    "field": field_changed,
                    "old_value": str(old_value) if old_value is not None else None,
                    "new_value": str(new_value) if new_value is not None else None,
                }
                for field_changed, old_value, new_value in edits
            ],
            "edited_by_user_external_id": get_user_external_id(g.db, username),
            "edited_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        },
    )

    g.db.commit()

    row = g.db.execute(
        text(
            "SELECT so_id, so_number, so_barcode, customer_name, status, "
            "       warehouse_id, ship_method, ship_address, source_system, "
            "       created_at "
            "  FROM sales_orders WHERE so_id = :sid"
        ),
        {"sid": so_id},
    ).fetchone()
    return jsonify({
        "so_id": row.so_id, "so_number": row.so_number, "so_barcode": row.so_barcode,
        "customer_name": row.customer_name, "status": row.status,
        "warehouse_id": row.warehouse_id, "ship_method": row.ship_method,
        "ship_address": row.ship_address, "source_system": row.source_system,
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "edited_fields": [e[0] for e in edits],
    })


@admin_bp.route("/sales-orders/<int:so_id>/address", methods=["PATCH"])
@require_auth
@require_admin_or_page_permission("sales-orders")
@validate_body(UpdateSalesOrderAddressRequest)
@with_db
def update_sales_order_address(so_id, validated):
    role = g.current_user.get("role")

    so = g.db.execute(
        text(f"""
            SELECT so_id, status, warehouse_id,
                   {", ".join(ADDRESS_FIELD_NAMES)}
              FROM sales_orders WHERE so_id = :sid FOR UPDATE
        """),
        {"sid": so_id},
    ).fetchone()
    if not so or not check_warehouse_access(so.warehouse_id)[0]:
        return jsonify({"error": "Pedido de venda não encontrado"}), 404
    if role != ROLE_ADMIN and so.status != SO_OPEN:
        return jsonify({
            "error": "não administradores só podem editar o endereço de pedidos de venda ABERTOS",
            "current_status": so.status,
        }), 403

    data = validated.model_dump(exclude_unset=True)
    if not data:
        return jsonify({"error": "nenhum campo de endereço informado"}), 400

    fields, params, edits = [], {"sid": so_id}, []
    for col, new_value in data.items():
        old_value = getattr(so, col)
        normalized_new = new_value if new_value != "" else None
        if old_value == normalized_new:
            continue
        fields.append(f"{col} = :{col}")
        params[col] = normalized_new
        edits.append((col, old_value, normalized_new))

    if not fields:
        return jsonify({"unchanged": True}), 200

    g.db.execute(
        text(f"UPDATE sales_orders SET {', '.join(fields)} WHERE so_id = :sid"),
        params,
    )

    for field_changed, old_value, new_value in edits:
        write_audit_log(
            g.db,
            action_type=ACTION_SO_ADDRESS_EDITED,
            entity_type="SO",
            entity_id=so_id,
            user_id=g.current_user["username"],
            warehouse_id=so.warehouse_id,
            details={
                "field_changed": field_changed,
                "old_value": old_value,
                "new_value": new_value,
            },
        )

    g.db.commit()
    return jsonify({
        "so_id": so_id,
        "edited_fields": [e[0] for e in edits],
    })


@admin_bp.route("/sales-orders/<int:so_id>/memo", methods=["PATCH"])
@require_auth
@require_admin_or_page_permission("fraud")
@validate_body(UpdateSalesOrderMemoRequest)
@with_db
def update_sales_order_memo(so_id, validated):
    so = g.db.execute(
        text("SELECT so_id, memo, warehouse_id FROM sales_orders WHERE so_id = :sid FOR UPDATE"),
        {"sid": so_id},
    ).fetchone()
    if not so:
        return jsonify({"error": "Pedido de venda não encontrado"}), 404

    new_memo = validated.memo if validated.memo != "" else None
    if so.memo == new_memo:
        return jsonify({"unchanged": True, "memo": so.memo}), 200

    g.db.execute(
        text("UPDATE sales_orders SET memo = :memo WHERE so_id = :sid"),
        {"memo": new_memo, "sid": so_id},
    )
    write_audit_log(
        g.db,
        action_type=ACTION_SO_MEMO_EDITED,
        entity_type="SO",
        entity_id=so_id,
        user_id=g.current_user["username"],
        warehouse_id=so.warehouse_id,
        details={"old_value": so.memo, "new_value": new_memo},
    )
    g.db.commit()
    return jsonify({"so_id": so_id, "memo": new_memo})


@admin_bp.route(
    "/sales-orders/<int:so_id>/lines/<int:so_line_id>/allocation", methods=["PATCH"]
)
@require_auth
@require_admin_or_page_permission("sales-orders")
@validate_body(UpdateLineAllocationRequest)
@with_db
def adjust_sales_order_line_allocation(so_id, so_line_id, validated):
    line = g.db.execute(
        text(
            "SELECT sol.so_line_id, sol.item_id, sol.quantity_ordered, "
            "       sol.quantity_allocated, sol.quantity_picked, so.warehouse_id "
            "  FROM sales_order_lines sol "
            "  JOIN sales_orders so ON so.so_id = sol.so_id "
            " WHERE sol.so_line_id = :lid AND sol.so_id = :sid "
            " FOR UPDATE OF sol"
        ),
        {"lid": so_line_id, "sid": so_id},
    ).fetchone()
    if not line:
        return jsonify({"error": "Linha do pedido de venda não encontrada"}), 404

    current = line.quantity_allocated
    target = max(
        line.quantity_picked,
        min(line.quantity_ordered, current + validated.delta),
    )
    if target == current:
        return jsonify(
            {"unchanged": True, "so_line_id": so_line_id, "quantity_allocated": current}
        ), 200

    if target > current:
        remaining = target - current
        rows = g.db.execute(
            text(
                "SELECT inventory_id, (quantity_on_hand - quantity_allocated) AS available "
                "  FROM inventory "
                " WHERE item_id = :iid AND warehouse_id = :wh "
                "   AND quantity_on_hand > quantity_allocated "
                " ORDER BY available DESC, inventory_id "
                " FOR UPDATE"
            ),
            {"iid": line.item_id, "wh": line.warehouse_id},
        ).fetchall()
        for inv in rows:
            if remaining <= 0:
                break
            take = min(remaining, int(inv.available))
            if take <= 0:
                continue
            g.db.execute(
                text(
                    "UPDATE inventory SET quantity_allocated = quantity_allocated + :q, "
                    "       updated_at = NOW() WHERE inventory_id = :iid"
                ),
                {"q": take, "iid": inv.inventory_id},
            )
            remaining -= take
        target -= remaining
    else:
        remaining = current - target
        rows = g.db.execute(
            text(
                "SELECT inventory_id, quantity_allocated FROM inventory "
                " WHERE item_id = :iid AND warehouse_id = :wh "
                "   AND quantity_allocated > 0 "
                " ORDER BY inventory_id ASC FOR UPDATE"
            ),
            {"iid": line.item_id, "wh": line.warehouse_id},
        ).fetchall()
        for inv in rows:
            if remaining <= 0:
                break
            dec = min(remaining, inv.quantity_allocated)
            g.db.execute(
                text(
                    "UPDATE inventory SET quantity_allocated = quantity_allocated - :q, "
                    "       updated_at = NOW() WHERE inventory_id = :iid"
                ),
                {"q": dec, "iid": inv.inventory_id},
            )
            remaining -= dec

    if target == current:
        g.db.rollback()
        return jsonify(
            {"unchanged": True, "so_line_id": so_line_id, "quantity_allocated": current}
        ), 200

    g.db.execute(
        text("UPDATE sales_order_lines SET quantity_allocated = :q WHERE so_line_id = :lid"),
        {"q": target, "lid": so_line_id},
    )
    write_audit_log(
        g.db,
        action_type=ACTION_SO_LINE_UPDATED,
        entity_type="SO",
        entity_id=so_id,
        user_id=g.current_user["username"],
        warehouse_id=line.warehouse_id,
        details={
            "field_changed": "quantity_allocated",
            "so_line_id": so_line_id,
            "old_value": current,
            "new_value": target,
        },
    )
    g.db.commit()
    return jsonify({"so_line_id": so_line_id, "quantity_allocated": target})


@admin_bp.route("/sales-orders/<int:so_id>/push-to-queue", methods=["POST"])
@require_auth
@require_admin_or_page_permission("fraud")
@with_db
def push_sales_order_to_queue(so_id):
    so = g.db.execute(
        text("SELECT so_id, status, warehouse_id FROM sales_orders WHERE so_id = :sid FOR UPDATE"),
        {"sid": so_id},
    ).fetchone()
    if not so:
        return jsonify({"error": "Pedido de venda não encontrado"}), 404
    if so.status != SO_FRAUD_REVIEW:
        return jsonify({
            "error": f"Só é possível enviar para a fila pedidos em FRAUD_REVIEW. Atual: {so.status}",
            "current_status": so.status,
        }), 409

    g.db.execute(
        text("UPDATE sales_orders SET status = :status WHERE so_id = :sid"),
        {"status": SO_OPEN, "sid": so_id},
    )
    write_audit_log(
        g.db,
        action_type=ACTION_SO_FRAUD_CLEARED,
        entity_type="SO",
        entity_id=so_id,
        user_id=g.current_user["username"],
        warehouse_id=so.warehouse_id,
        details={"from_status": SO_FRAUD_REVIEW, "to_status": SO_OPEN},
    )
    g.db.commit()
    return jsonify({"so_id": so_id, "status": SO_OPEN})


@admin_bp.route("/sales-orders/<int:so_id>/cancel", methods=["POST"])
@require_auth
@require_admin_or_page_permission("sales-orders")
@with_db
def cancel_sales_order(so_id):
    username = g.current_user["username"]
    try:
        result = _cancel_so(
            g.db, so_id=so_id, source="admin", username=username,
        )
    except CancelNotAllowed as exc:
        if exc.current_status == "UNKNOWN":
            return jsonify({"error": "Pedido de venda não encontrado"}), 404
        return jsonify({
            "error": str(exc),
            "current_status": exc.current_status,
        }), 400
    g.db.commit()

    for event_type, payload, warehouse_id in result.get("deferred_notifications", []):
        dispatch_backorder_notification(
            event_type=event_type,
            payload=payload,
            warehouse_id=warehouse_id,
        )

    return jsonify({
        "message": "Pedido de venda cancelado",
        "pre_status": result["pre_status"],
        "audit_log_id": result["audit_log_id"],
    })


@admin_bp.route("/sales-orders/<int:so_id>/revert-status", methods=["POST"])
@require_auth
@require_admin_or_page_permission("sales-orders")
@validate_body(RevertSalesOrderStatusRequest)
@with_db
def revert_sales_order_status(so_id, validated):
    try:
        result = _revert_so_status(
            g.db,
            so_id=so_id,
            new_status=validated.new_status,
            release_pick_task_ids=validated.release_pick_task_ids,
            username=g.current_user["username"],
        )
    except RevertNotAllowed as exc:
        status_code = 404 if exc.kind == "not_found" else (
            409 if exc.kind == "picked_qty_remaining" else 400
        )
        body = {"error": str(exc), "kind": exc.kind, **exc.context}
        return jsonify(body), status_code
    g.db.commit()
    return jsonify({
        "message": "Status do pedido de venda revertido",
        **result,
    })


@admin_bp.route(
    "/sales-orders/<int:so_id>/lines/<int:so_line_id>/available-bins",
    methods=["GET"],
)
@require_auth
@require_admin_or_page_permission("sales-orders")
@with_db
def admin_pick_available_bins(so_id, so_line_id):
    so = g.db.execute(
        text(
            "SELECT s.warehouse_id, l.item_id "
            "  FROM sales_orders s "
            "  JOIN sales_order_lines l ON l.so_id = s.so_id "
            " WHERE s.so_id = :sid AND l.so_line_id = :lid"
        ),
        {"sid": so_id, "lid": so_line_id},
    ).fetchone()
    if so is None:
        return jsonify({
            "error": "linha do pedido de venda não encontrada ou não pertence a este PV",
        }), 404

    rows = g.db.execute(
        text(
            """
            SELECT b.bin_id, b.bin_code, z.zone_name,
                   inv.quantity_on_hand, inv.quantity_allocated,
                   (inv.quantity_on_hand - inv.quantity_allocated)
                       AS quantity_available,
                   pb.priority AS preferred_priority
              FROM inventory inv
              JOIN bins b   ON b.bin_id = inv.bin_id
              JOIN zones z  ON z.zone_id = b.zone_id
              LEFT JOIN preferred_bins pb
                ON pb.item_id = inv.item_id AND pb.bin_id = inv.bin_id
             WHERE inv.item_id = :iid
               AND b.warehouse_id = :wh
               AND inv.quantity_on_hand - inv.quantity_allocated > 0
             ORDER BY pb.priority NULLS LAST, b.bin_code ASC
            """
        ),
        {"iid": so.item_id, "wh": so.warehouse_id},
    ).fetchall()

    return jsonify({
        "warehouse_id": so.warehouse_id,
        "item_id": so.item_id,
        "bins": [
            {
                "bin_id": r.bin_id,
                "bin_code": r.bin_code,
                "zone_name": r.zone_name,
                "quantity_on_hand": r.quantity_on_hand,
                "quantity_allocated": r.quantity_allocated,
                "quantity_available": r.quantity_available,
                "preferred_priority": r.preferred_priority,
            }
            for r in rows
        ],
    })


@admin_bp.route("/sales-orders/<int:so_id>/admin-pick", methods=["POST"])
@require_auth
@require_admin_or_page_permission("sales-orders")
@validate_body(AdminPickRequest)
@with_db
def admin_pick_sales_order(so_id, validated):
    role = g.current_user.get("role")
    if role != ROLE_ADMIN and not has_override(OVERRIDE_SO_FULL_EDIT):
        return jsonify({
            "error": "a separação admin exige ADMIN ou a permissão so-full-edit",
        }), 403

    try:
        result = record_admin_pick(
            g.db,
            so_id=so_id,
            picks=[ln.model_dump() for ln in validated.lines],
            username=g.current_user["username"],
        )
        promoted = maybe_promote_so_to_picked(
            g.db,
            so_id=so_id,
            username=g.current_user["username"],
        )
    except AdminPickError as exc:
        status_code = 409 if exc.kind == "insufficient_available" else 422
        return jsonify({
            "error": str(exc),
            "kind": exc.kind,
            **exc.context,
        }), status_code

    g.db.commit()
    return jsonify({
        "message": "Separação admin aplicada",
        "promoted_to_picked": bool(promoted),
        **result,
    })


@admin_bp.route("/sales-orders/<int:so_id>/void-return", methods=["POST"])
@require_auth
@require_role(ROLE_ADMIN)
@with_db
def void_return_order(so_id):
    username = g.current_user["username"]
    try:
        result = _void_return(g.db, so_id=so_id, username=username)
    except ReturnVoidNotAllowed as exc:
        if exc.reason == "not_found":
            return jsonify({"error": "Pedido de devolução não encontrado"}), 404
        return jsonify({
            "error": str(exc),
            "reason": exc.reason,
            "current_status": exc.current_status,
        }), 409
    g.db.commit()
    return jsonify({
        "message": "Devolução já anulada" if result["already_voided"] else "Devolução anulada",
        "so_number": result["so_number"],
        "audit_log_id": result["audit_log_id"],
    })


ADDRESS_COPY_FIELDS = (
    "billing_address_name", "billing_address_line1", "billing_address_line2",
    "billing_address_city", "billing_address_state",
    "billing_address_postal_code", "billing_address_country",
    "billing_address_phone",
    "shipping_address_name", "shipping_address_line1", "shipping_address_line2",
    "shipping_address_city", "shipping_address_state",
    "shipping_address_postal_code", "shipping_address_country",
    "shipping_address_phone",
)


def _select_so_for_partial_fulfill(db, so_id):
    cols = (
        "so_id, so_number, external_id, status, warehouse_id, parent_so_id, "
        "order_type, customer_name, customer_id, customer_phone, "
        "customer_address, ship_method, ship_address, source_system, memo, "
        "created_by, "
        + ", ".join(ADDRESS_COPY_FIELDS)
    )
    return db.execute(
        text(f"SELECT {cols} FROM sales_orders WHERE so_id = :sid FOR UPDATE"),
        {"sid": so_id},
    ).fetchone()


def _write_short_adjustment(db, *, item_id, warehouse_id, short_qty, reason_detail, bo_so_number, username):
    bin_row = db.execute(
        text(
            "SELECT bin_id, quantity_on_hand, quantity_allocated "
            "  FROM inventory "
            " WHERE item_id = :iid AND warehouse_id = :wid "
            "   AND (quantity_on_hand - quantity_allocated) > 0 "
            " ORDER BY (quantity_on_hand - quantity_allocated) DESC, bin_id ASC "
            " LIMIT 1"
        ),
        {"iid": item_id, "wid": warehouse_id},
    ).fetchone()
    if not bin_row:
        return 0
    available = bin_row.quantity_on_hand - bin_row.quantity_allocated
    adj_qty = min(available, short_qty)
    if adj_qty <= 0:
        return 0
    db.execute(
        text(
            "UPDATE inventory "
            "   SET quantity_on_hand = GREATEST(0, quantity_on_hand - :qty), "
            "       updated_at = NOW() "
            " WHERE item_id = :iid AND bin_id = :bid"
        ),
        {"qty": adj_qty, "iid": item_id, "bid": bin_row.bin_id},
    )
    db.execute(
        text(
            "INSERT INTO inventory_adjustments ("
            "  item_id, bin_id, warehouse_id, quantity_change, reason_code, "
            "  reason_detail, status, adjusted_by, adjusted_at, external_id"
            ") VALUES ("
            "  :iid, :bid, :wid, :qty_change, :reason_code, :reason_detail, "
            "  :status, :user, NOW(), :ext_id"
            ")"
        ),
        {
            "iid": item_id,
            "bid": bin_row.bin_id,
            "wid": warehouse_id,
            "qty_change": -adj_qty,
            "reason_code": ADJ_REASON_SHORT,
            "reason_detail": f"{reason_detail} (BO: {bo_so_number})",
            "status": ADJ_APPROVED,
            "user": username,
            "ext_id": str(uuid.uuid4()),
        },
    )
    return adj_qty


@admin_bp.route("/sales-orders/<int:so_id>/partial-fulfill", methods=["POST"])
@require_auth
@require_admin_or_page_permission("sales-orders")
@validate_body(PartialFulfillRequest)
@with_db
def partial_fulfill_sales_order(so_id, validated):
    so = _select_so_for_partial_fulfill(g.db, so_id)
    if not so:
        return jsonify({"error": "Pedido de venda não encontrado"}), 404

    if so.status not in (SO_OPEN, SO_PICKED):
        return jsonify({
            "error": f"Só é possível atender parcialmente pedidos ABERTOS ou SEPARADOS. Atual: {so.status}",
            "current_status": so.status,
        }), 400

    if not order_type_allows_fulfillment_ops(so.order_type):
        return jsonify({"error": "Não é possível atender parcialmente um PV de devolução."}), 400

    if so.order_type == ORDER_TYPE_BACKORDER:
        return jsonify({
            "error": "Este PV é uma pendência; cancele-o e crie um novo PV independente em vez de encadear pendências.",
            "parent_so_id": so.parent_so_id,
        }), 400

    role = g.current_user.get("role")
    if so.status == SO_PICKED and role != ROLE_ADMIN and not has_override(OVERRIDE_SO_FULL_EDIT):
        return jsonify({
            "error": "Atender parcialmente um pedido SEPARADO exige ADMIN ou a permissão so-full-edit.",
            "current_status": so.status,
        }), 403

    bo_so_number = f"{so.so_number}-BO"
    reason_detail_base = (validated.reason_detail or "partial-fulfill").strip() or "partial-fulfill"
    username = g.current_user["username"]

    line_inputs = []
    for entry in validated.lines:
        line = g.db.execute(
            text(
                "SELECT sol.so_line_id, sol.item_id, sol.quantity_ordered, "
                "       sol.quantity_picked, sol.line_number, "
                "       i.sku, i.item_name, i.external_id AS item_external_id "
                "  FROM sales_order_lines sol "
                "  JOIN items i ON i.item_id = sol.item_id "
                " WHERE sol.so_line_id = :sol_id AND sol.so_id = :sid "
                " FOR UPDATE OF sol"
            ),
            {"sol_id": entry.so_line_id, "sid": so_id},
        ).fetchone()
        if not line:
            return jsonify({
                "error": f"so_line_id {entry.so_line_id} não está no PV {so.so_number}",
            }), 400
        unshipped = line.quantity_ordered - line.quantity_picked
        if entry.short_qty > unshipped:
            return jsonify({
                "error": (
                    f"short_qty {entry.short_qty} na linha {line.line_number} excede a qtd. não expedida ({line.quantity_ordered} pedido - {line.quantity_picked} separado = {unshipped})"
                ),
                "so_line_id": entry.so_line_id,
            }), 400
        line_inputs.append((entry, line))

    short_summary = []
    for entry, line in line_inputs:
        new_qty = line.quantity_ordered - entry.short_qty
        if new_qty == 0:
            g.db.execute(
                text("DELETE FROM sales_order_lines WHERE so_line_id = :sol_id"),
                {"sol_id": line.so_line_id},
            )
        else:
            g.db.execute(
                text(
                    "UPDATE sales_order_lines SET quantity_ordered = :qty "
                    " WHERE so_line_id = :sol_id"
                ),
                {"qty": new_qty, "sol_id": line.so_line_id},
            )

        adj_qty = _write_short_adjustment(
            g.db,
            item_id=line.item_id,
            warehouse_id=so.warehouse_id,
            short_qty=entry.short_qty,
            reason_detail=reason_detail_base,
            bo_so_number=bo_so_number,
            username=username,
        )

        short_summary.append({
            "so_line_id": line.so_line_id,
            "item_id": line.item_id,
            "sku": line.sku,
            "item_name": line.item_name,
            "item_external_id": str(line.item_external_id),
            "line_number": line.line_number,
            "ordered_before": line.quantity_ordered,
            "short_qty": entry.short_qty,
            "ordered_after": new_qty,
            "line_deleted": new_qty == 0,
            "adjustment_qty": adj_qty,
        })

    bo_memo = f"[BACKORDER from {so.so_number}]\n" + (so.memo or "")
    bo_external_id = str(uuid.uuid4())
    address_cols = ", ".join(ADDRESS_COPY_FIELDS)
    address_binds = ", ".join(f":{f}" for f in ADDRESS_COPY_FIELDS)
    address_params = {f: getattr(so, f) for f in ADDRESS_COPY_FIELDS}

    bo_row = g.db.execute(
        text(f"""
            INSERT INTO sales_orders (
                so_number, customer_name, customer_id, customer_phone,
                customer_address, status, warehouse_id, ship_method,
                ship_address, {address_cols},
                memo, order_total, customer_shipping_paid,
                order_type, parent_so_id, backorder_opened_at,
                created_by, external_id, source_system
            ) VALUES (
                :so_number, :customer_name, :customer_id, :customer_phone,
                :customer_address, :status, :warehouse_id, :ship_method,
                :ship_address, {address_binds},
                :memo, NULL, NULL,
                :order_type, :parent_so_id, NOW(),
                :created_by, :external_id, :source_system
            ) RETURNING so_id
        """),
        {
            "so_number": bo_so_number,
            "customer_name": so.customer_name,
            "customer_id": so.customer_id,
            "customer_phone": so.customer_phone,
            "customer_address": so.customer_address,
            "status": SO_WAITING_STOCK,
            "warehouse_id": so.warehouse_id,
            "ship_method": so.ship_method,
            "ship_address": so.ship_address,
            "memo": bo_memo,
            "order_type": ORDER_TYPE_BACKORDER,
            "parent_so_id": so.so_id,
            "created_by": username,
            "external_id": bo_external_id,
            "source_system": so.source_system,
            **address_params,
        },
    ).fetchone()
    bo_so_id = bo_row.so_id

    for idx, shrink in enumerate(short_summary, 1):
        g.db.execute(
            text(
                "INSERT INTO sales_order_lines "
                "  (so_id, item_id, quantity_ordered, line_number, status) "
                "VALUES (:sid, :iid, :qty, :ln, 'PENDING')"
            ),
            {
                "sid": bo_so_id,
                "iid": shrink["item_id"],
                "qty": shrink["short_qty"],
                "ln": idx,
            },
        )

    write_audit_log(
        g.db,
        action_type=ACTION_PARTIAL_FULFILL,
        entity_type="SO",
        entity_id=so.so_id,
        user_id=username,
        warehouse_id=so.warehouse_id,
        details={
            "kind": "shrink",
            "bo_so_id": bo_so_id,
            "bo_so_number": bo_so_number,
            "reason_detail": reason_detail_base,
            "pre_status": so.status,
            "lines": [
                {
                    k: v for k, v in s.items()
                    if k in (
                        "so_line_id", "sku", "line_number", "ordered_before",
                        "short_qty", "ordered_after", "line_deleted",
                        "adjustment_qty",
                    )
                }
                for s in short_summary
            ],
        },
    )
    write_audit_log(
        g.db,
        action_type=ACTION_PARTIAL_FULFILL,
        entity_type="SO",
        entity_id=bo_so_id,
        user_id=username,
        warehouse_id=so.warehouse_id,
        details={
            "kind": "created_from_partial_fulfill",
            "parent_so_id": so.so_id,
            "parent_so_number": so.so_number,
            "lines": [
                {"sku": s["sku"], "qty": s["short_qty"]} for s in short_summary
            ],
        },
    )

    user_external_id = get_user_external_id(g.db, username)
    opened_at = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
    backorder_opened_payload = {
        "backorder_so_external_id": bo_external_id,
        "backorder_so_number": bo_so_number,
        "parent_so_external_id": str(so.external_id),
        "parent_so_number": so.so_number,
        "warehouse_id": so.warehouse_id,
        "customer_name": so.customer_name,
        "items": [
            {
                "item_external_id": s["item_external_id"],
                "sku": s["sku"],
                "item_name": s["item_name"],
                "qty": s["short_qty"],
            }
            for s in short_summary
        ],
        "opened_by_user_external_id": user_external_id,
        "opened_at": opened_at,
    }
    emit_event(
        g.db,
        event_type="backorder.opened",
        event_version=1,
        aggregate_type="sales_order",
        aggregate_id=bo_so_id,
        aggregate_external_id=bo_external_id,
        warehouse_id=so.warehouse_id,
        source_txn_id=g.source_txn_id,
        payload=backorder_opened_payload,
    )

    g.db.commit()

    dispatch_backorder_notification(
        event_type="backorder.opened",
        payload=backorder_opened_payload,
        warehouse_id=so.warehouse_id,
    )

    return jsonify({
        "original_so": {
            "so_id": so.so_id,
            "so_number": so.so_number,
            "status": so.status,
        },
        "backorder_so": {
            "so_id": bo_so_id,
            "so_number": bo_so_number,
            "status": SO_WAITING_STOCK,
            "external_id": bo_external_id,
        },
        "shrink_summary": short_summary,
    })


@admin_bp.route("/sales-orders/<int:bo_so_id>/cancel-backorder", methods=["POST"])
@require_auth
@require_admin_or_page_permission("sales-orders")
@validate_body(CancelBackorderRequest)
@with_db
def cancel_backorder(bo_so_id, validated):
    reason = (validated.cancellation_reason or CANCEL_REASON_OTHER).strip()
    if reason not in CANCEL_REASONS:
        return jsonify({
            "error": (
                f"cancellation_reason inválido. Permitidos: {', '.join(CANCEL_REASONS)}"
            ),
        }), 400

    bo = g.db.execute(
        text(
            "SELECT so_id, status, parent_so_id, order_type "
            "  FROM sales_orders WHERE so_id = :sid"
        ),
        {"sid": bo_so_id},
    ).fetchone()
    if not bo:
        return jsonify({"error": "Pedido de venda não encontrado"}), 404
    if bo.parent_so_id is None or bo.order_type != ORDER_TYPE_BACKORDER:
        return jsonify({
            "error": (
                "Não é um PV de pendência. Use /cancel para pedidos que não são pendências."
            ),
        }), 400
    if bo.status == SO_CANCELLED:
        return jsonify({
            "error": "Pendência já cancelada.",
            "current_status": bo.status,
        }), 400

    g.db.execute(
        text(
            "UPDATE sales_orders SET cancellation_reason = :reason "
            " WHERE so_id = :sid"
        ),
        {"reason": reason, "sid": bo_so_id},
    )

    try:
        result = _cancel_so(
            g.db, so_id=bo_so_id, source="admin",
            username=g.current_user["username"],
        )
    except CancelNotAllowed as exc:
        if exc.current_status == "UNKNOWN":
            return jsonify({"error": "Pedido de venda não encontrado"}), 404
        return jsonify({
            "error": str(exc),
            "current_status": exc.current_status,
        }), 400

    if reason == CANCEL_REASON_REFUNDED:
        g.db.execute(
            text("UPDATE sales_orders SET status = :st WHERE so_id = :sid"),
            {"st": SO_REFUNDED, "sid": bo_so_id},
        )

    g.db.commit()

    for event_type, payload, warehouse_id in result.get("deferred_notifications", []):
        dispatch_backorder_notification(
            event_type=event_type,
            payload=payload,
            warehouse_id=warehouse_id,
        )

    return jsonify({
        "message": "Pendência cancelada",
        "bo_so_id": bo_so_id,
        "cancellation_reason": reason,
        "audit_log_id": result["audit_log_id"],
    })


@admin_bp.route("/backorders", methods=["GET"])
@require_auth
@require_admin_or_page_permission("backorders")
@with_db
def list_backorders():
    tab = (request.args.get("tab") or "waiting").lower()
    warehouse_id = request.args.get("warehouse_id", type=int)

    if tab == "waiting":
        status_clause = "bo.status = :waiting"
        params = {"waiting": SO_WAITING_STOCK}
    elif tab in ("ready-to-ship", "ready_to_ship", "ready"):
        status_clause = (
            "bo.status IN (:s_open, :s_picked, :s_packed) "
            "  AND bo.backorder_opened_at IS NOT NULL"
        )
        params = {"s_open": SO_OPEN, "s_picked": SO_PICKED, "s_packed": SO_PACKED}
    else:
        return jsonify({
            "error": "tab deve ser 'waiting' ou 'ready-to-ship'",
            "got": tab,
        }), 400

    if warehouse_id:
        status_clause += " AND bo.warehouse_id = :wid"
        params["wid"] = warehouse_id

    rows = g.db.execute(
        text(
            f"""
            SELECT bo.so_id, bo.so_number, bo.warehouse_id, bo.status,
                   bo.customer_name, bo.backorder_opened_at,
                   bo.backorder_fulfillable_at,
                   parent.so_number AS parent_so_number,
                   EXTRACT(EPOCH FROM (NOW() - bo.backorder_opened_at))::bigint AS waiting_seconds
              FROM sales_orders bo
              LEFT JOIN sales_orders parent ON parent.so_id = bo.parent_so_id
             WHERE {status_clause}
             ORDER BY bo.backorder_opened_at ASC
            """
        ),
        params,
    ).fetchall()

    so_ids = [r.so_id for r in rows]
    warehouse_by_so = {r.so_id: r.warehouse_id for r in rows}
    items_by_so = {}
    if so_ids:
        line_rows = g.db.execute(
            text(
                "SELECT sol.so_id, sol.item_id, i.sku, i.item_name, "
                "       sol.quantity_ordered "
                "  FROM sales_order_lines sol "
                "  JOIN items i ON i.item_id = sol.item_id "
                " WHERE sol.so_id = ANY(:so_ids) "
                " ORDER BY sol.line_number"
            ),
            {"so_ids": so_ids},
        ).fetchall()

        open_po_by_item = {}
        item_ids = sorted({lr.item_id for lr in line_rows})
        if item_ids:
            po_rows = g.db.execute(
                text(
                    """
                    SELECT DISTINCT ON (pol.item_id, po.warehouse_id)
                           pol.item_id, po.warehouse_id, po.po_number,
                           po.expected_date,
                           (pol.quantity_ordered - pol.quantity_received)
                               AS quantity_remaining
                      FROM purchase_orders po
                      JOIN purchase_order_lines pol ON pol.po_id = po.po_id
                     WHERE po.status IN (:po_open, :po_partial)
                       AND po.warehouse_id = ANY(:wids)
                       AND pol.item_id = ANY(:item_ids)
                       AND pol.quantity_received < pol.quantity_ordered
                     ORDER BY pol.item_id, po.warehouse_id,
                              po.expected_date ASC NULLS LAST, po.po_id ASC
                    """
                ),
                {
                    "po_open": PO_OPEN,
                    "po_partial": PO_PARTIAL,
                    "wids": sorted(set(warehouse_by_so.values())),
                    "item_ids": item_ids,
                },
            ).fetchall()
            open_po_by_item = {
                (pr.item_id, pr.warehouse_id): {
                    "po_number": pr.po_number,
                    "expected_date": (
                        pr.expected_date.isoformat() if pr.expected_date else None
                    ),
                    "quantity_remaining": pr.quantity_remaining,
                }
                for pr in po_rows
            }

        for lr in line_rows:
            items_by_so.setdefault(lr.so_id, []).append({
                "sku": lr.sku,
                "item_name": lr.item_name,
                "qty": lr.quantity_ordered,
                "open_po": open_po_by_item.get(
                    (lr.item_id, warehouse_by_so.get(lr.so_id))
                ),
            })

    return jsonify({
        "tab": tab,
        "backorders": [
            {
                "so_id":           r.so_id,
                "so_number":       r.so_number,
                "parent_so_number": r.parent_so_number,
                "warehouse_id":    r.warehouse_id,
                "status":          r.status,
                "customer_name":   r.customer_name,
                "items":           items_by_so.get(r.so_id, []),
                "days_waiting":    (int(r.waiting_seconds) // 86400) if r.waiting_seconds else 0,
                "backorder_opened_at": (
                    r.backorder_opened_at.isoformat()
                    if r.backorder_opened_at else None
                ),
                "fulfillable_since": (
                    r.backorder_fulfillable_at.isoformat()
                    if r.backorder_fulfillable_at else None
                ),
            }
            for r in rows
        ],
    })


@admin_bp.route("/sales-orders/<int:so_id>/admin-ship", methods=["POST"])
@require_auth
@require_admin_or_page_permission("sales-orders")
@with_db
def admin_ship_sales_order(so_id):
    role = g.current_user.get("role")
    if role != ROLE_ADMIN and not has_override(OVERRIDE_SO_FULL_EDIT):
        return jsonify({
            "error": "a expedição admin exige ADMIN ou a permissão so-full-edit",
        }), 403

    body = request.get_json(silent=True) or {}
    acknowledge_shortfall = bool(body.get("acknowledge_shortfall"))

    try:
        result = record_admin_ship(
            g.db,
            so_id=so_id,
            username=g.current_user["username"],
            source_txn_id=g.source_txn_id,
            acknowledge_shortfall=acknowledge_shortfall,
        )
    except AdminShipError as exc:
        status_code = {
            "already_fulfilled": 409,
            "not_found": 404,
        }.get(exc.kind, 422)
        g.db.rollback()
        return jsonify({
            "error": str(exc),
            "kind": exc.kind,
            **exc.context,
        }), status_code
    except ValueError as exc:
        g.db.rollback()
        return jsonify({"error": str(exc)}), 422

    g.db.commit()
    return jsonify({
        "message": "Expedição admin aplicada",
        "fulfillment_id": result["fulfillment_id"],
        "lines_shipped": result["lines_shipped"],
        "total_quantity": result["total_quantity"],
    })


@admin_bp.route("/sales-orders/<int:so_id>/create-rma", methods=["POST"])
@require_auth
@require_admin_or_page_permission("sales-orders")
@validate_body(CreateRmaRequest)
@with_db
def create_rma_route(so_id, validated):
    try:
        result = _create_rma(
            g.db,
            original_so_id=so_id,
            lines=[ln.model_dump() for ln in validated.lines],
            created_by=g.current_user["username"],
            memo=validated.memo,
        )
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    g.db.commit()
    return jsonify({"message": "RMA criado", **result}), 201


@admin_bp.route("/sales-orders/<int:so_id>/receive-return", methods=["POST"])
@require_auth
@require_admin_or_page_permission("sales-orders")
@validate_body(ReceiveRmaRequest)
@with_db
def receive_return_route(so_id, validated):
    username = g.current_user["username"]
    try:
        result = _receive_rma(
            g.db,
            rma_so_id=so_id,
            item_id=validated.item_id,
            quantity=validated.quantity,
            warehouse_id=validated.warehouse_id,
            bin_id=validated.bin_id,
            received_by=username,
            received_by_external_id=get_user_external_id(g.db, username),
            source_txn_id=g.source_txn_id,
            notes=validated.notes,
            idempotency_key=validated.idempotency_key,
        )
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    g.db.commit()
    return jsonify({"message": "Devolução recebida", **result})


SO_LINE_EDIT_TERMINAL_STATUSES = {SO_SHIPPED, SO_CANCELLED}


def _so_line_edit_gate(so):
    if so.status in SO_LINE_EDIT_TERMINAL_STATUSES:
        return False, (jsonify({
            "error": f"Não é possível editar linhas de um pedido {so.status}",
            "current_status": so.status,
        }), 400)
    role = g.current_user.get("role")
    if role == ROLE_ADMIN:
        return True, None
    if so.status == SO_OPEN:
        return True, None
    if has_override(OVERRIDE_SO_FULL_EDIT):
        return True, None
    return False, (jsonify({
        "error": "Editar linhas após ABERTO exige ADMIN ou a permissão so-full-edit",
        "current_status": so.status,
    }), 403)


def _release_so_line_allocation(db, so_line_id: int, warehouse_id: int) -> int:
    line = db.execute(
        text(
            "SELECT so_line_id, item_id, quantity_allocated "
            "  FROM sales_order_lines WHERE so_line_id = :sol_id"
        ),
        {"sol_id": so_line_id},
    ).fetchone()
    if not line or line.quantity_allocated == 0:
        return 0

    tasks = db.execute(
        text(
            "SELECT bin_id, quantity_to_pick FROM pick_tasks "
            " WHERE so_line_id = :sol_id AND status = :task_status"
        ),
        {"sol_id": so_line_id, "task_status": TASK_PENDING},
    ).fetchall()
    released_total = 0
    for task in tasks:
        db.execute(
            text(
                "UPDATE inventory "
                "   SET quantity_allocated = GREATEST(0, quantity_allocated - :qty) "
                " WHERE item_id = :iid AND bin_id = :bid"
            ),
            {"qty": task.quantity_to_pick, "iid": line.item_id, "bid": task.bin_id},
        )
        released_total += task.quantity_to_pick

    db.execute(
        text(
            "DELETE FROM pick_tasks "
            " WHERE so_line_id = :sol_id AND status = :task_status"
        ),
        {"sol_id": so_line_id, "task_status": TASK_PENDING},
    )
    db.execute(
        text(
            "UPDATE sales_order_lines SET quantity_allocated = 0 "
            " WHERE so_line_id = :sol_id"
        ),
        {"sol_id": so_line_id},
    )
    return released_total


@admin_bp.route("/sales-orders/<int:so_id>/lines", methods=["POST"])
@require_auth
@require_admin_or_page_permission("sales-orders")
@validate_body(AddSalesOrderLineRequest)
@with_db
def add_sales_order_line(so_id, validated):
    data = validated.model_dump()

    so = g.db.execute(
        text("SELECT so_id, status, warehouse_id FROM sales_orders WHERE so_id = :sid FOR UPDATE"),
        {"sid": so_id},
    ).fetchone()
    if not so:
        return jsonify({"error": "Pedido de venda não encontrado"}), 404

    allowed, err = _so_line_edit_gate(so)
    if not allowed:
        return err

    item = g.db.execute(
        text("SELECT item_id, sku FROM items WHERE item_id = :iid"),
        {"iid": data["item_id"]},
    ).fetchone()
    if not item:
        return jsonify({"error": f"Material {data['item_id']} não encontrado"}), 400

    dup = g.db.execute(
        text("SELECT 1 FROM sales_order_lines WHERE so_id = :sid AND item_id = :iid"),
        {"sid": so_id, "iid": data["item_id"]},
    ).fetchone()
    if dup:
        return jsonify({"error": f"O material {item.sku} já está neste PV"}), 400

    next_ln = g.db.execute(
        text("SELECT COALESCE(MAX(line_number), 0) + 1 FROM sales_order_lines WHERE so_id = :sid"),
        {"sid": so_id},
    ).scalar()

    result = g.db.execute(
        text(
            """
            INSERT INTO sales_order_lines
                (so_id, item_id, quantity_ordered, line_number)
            VALUES (:sid, :iid, :qty, :ln)
            RETURNING so_line_id
            """
        ),
        {
            "sid": so_id, "iid": data["item_id"],
            "qty": data["quantity_ordered"], "ln": next_ln,
        },
    )
    so_line_id = result.fetchone()[0]

    write_audit_log(
        g.db,
        ACTION_SO_LINE_ADDED,
        "SO_LINE",
        so_line_id,
        g.current_user["user_id"],
        so.warehouse_id,
        details={
            "so_id": so_id, "sku": item.sku,
            "quantity_ordered": data["quantity_ordered"],
        },
    )
    g.db.commit()

    return jsonify({
        "so_line_id": so_line_id, "so_id": so_id,
        "item_id": data["item_id"], "sku": item.sku,
        "quantity_ordered": data["quantity_ordered"],
        "quantity_allocated": 0, "quantity_picked": 0,
        "quantity_packed": 0, "quantity_shipped": 0,
        "line_number": next_ln,
    }), 201


@admin_bp.route("/sales-orders/<int:so_id>/lines/<int:so_line_id>", methods=["PATCH"])
@require_auth
@require_admin_or_page_permission("sales-orders")
@validate_body(UpdateSalesOrderLineRequest)
@with_db
def update_sales_order_line(so_id, so_line_id, validated):
    data = validated.model_dump()

    so = g.db.execute(
        text("SELECT so_id, status, warehouse_id FROM sales_orders WHERE so_id = :sid FOR UPDATE"),
        {"sid": so_id},
    ).fetchone()
    if not so:
        return jsonify({"error": "Pedido de venda não encontrado"}), 404

    allowed, err = _so_line_edit_gate(so)
    if not allowed:
        return err

    line = g.db.execute(
        text(
            """
            SELECT sol.so_line_id, sol.quantity_ordered, sol.quantity_allocated,
                   sol.quantity_picked, sol.quantity_packed, sol.quantity_shipped,
                   i.sku
              FROM sales_order_lines sol JOIN items i ON i.item_id = sol.item_id
             WHERE sol.so_line_id = :sol_id AND sol.so_id = :sid
            """
        ),
        {"sol_id": so_line_id, "sid": so_id},
    ).fetchone()
    if not line:
        return jsonify({"error": "Linha não encontrada"}), 404

    new_qty = data["quantity_ordered"]
    picked_or_packed = max(line.quantity_picked, line.quantity_packed)
    if new_qty < picked_or_packed:
        return jsonify({
            "error": (
                f"quantity_ordered ({new_qty}) não pode ser menor que a quantidade já separada/embalada ({picked_or_packed})"
            ),
        }), 400
    if new_qty < line.quantity_shipped:
        return jsonify({
            "error": (
                f"quantity_ordered ({new_qty}) não pode ser menor que a quantidade já expedida ({line.quantity_shipped})"
            ),
        }), 400

    released = 0
    if new_qty < line.quantity_allocated and line.quantity_allocated > 0:
        released = _release_so_line_allocation(g.db, so_line_id, so.warehouse_id)
        if released > 0:
            write_audit_log(
                g.db,
                ACTION_SO_ALLOCATION_RELEASED,
                "SO_LINE",
                so_line_id,
                g.current_user["user_id"],
                so.warehouse_id,
                details={
                    "so_id": so_id, "sku": line.sku,
                    "released_quantity": released,
                    "reason": "line_quantity_reduced",
                },
            )

    g.db.execute(
        text(
            "UPDATE sales_order_lines SET quantity_ordered = :qty "
            " WHERE so_line_id = :sol_id"
        ),
        {"qty": new_qty, "sol_id": so_line_id},
    )

    write_audit_log(
        g.db,
        ACTION_SO_LINE_UPDATED,
        "SO_LINE",
        so_line_id,
        g.current_user["user_id"],
        so.warehouse_id,
        details={
            "so_id": so_id, "sku": line.sku,
            "old_quantity_ordered": line.quantity_ordered,
            "new_quantity_ordered": new_qty,
        },
    )
    g.db.commit()
    return jsonify({
        "so_line_id": so_line_id,
        "quantity_ordered": new_qty,
        "released_allocation": released,
    })


@admin_bp.route("/sales-orders/<int:so_id>/lines/<int:so_line_id>", methods=["DELETE"])
@require_auth
@require_admin_or_page_permission("sales-orders")
@with_db
def delete_sales_order_line(so_id, so_line_id):
    so = g.db.execute(
        text("SELECT so_id, status, warehouse_id FROM sales_orders WHERE so_id = :sid FOR UPDATE"),
        {"sid": so_id},
    ).fetchone()
    if not so:
        return jsonify({"error": "Pedido de venda não encontrado"}), 404

    allowed, err = _so_line_edit_gate(so)
    if not allowed:
        return err

    line = g.db.execute(
        text(
            """
            SELECT sol.so_line_id, sol.quantity_ordered, sol.quantity_allocated,
                   sol.quantity_picked, sol.quantity_packed, sol.quantity_shipped,
                   i.sku
              FROM sales_order_lines sol JOIN items i ON i.item_id = sol.item_id
             WHERE sol.so_line_id = :sol_id AND sol.so_id = :sid
            """
        ),
        {"sol_id": so_line_id, "sid": so_id},
    ).fetchone()
    if not line:
        return jsonify({"error": "Linha não encontrada"}), 404

    if line.quantity_picked > 0 or line.quantity_packed > 0 or line.quantity_shipped > 0:
        return jsonify({
            "error": (
                "A linha tem unidades separadas/embaladas/expedidas; desfaça pela anulação da expedição ou pela separação com falta antes de remover a linha"
            ),
            "quantity_picked": line.quantity_picked,
            "quantity_packed": line.quantity_packed,
            "quantity_shipped": line.quantity_shipped,
        }), 400

    released = 0
    if line.quantity_allocated > 0:
        released = _release_so_line_allocation(g.db, so_line_id, so.warehouse_id)
        if released > 0:
            write_audit_log(
                g.db,
                ACTION_SO_ALLOCATION_RELEASED,
                "SO_LINE",
                so_line_id,
                g.current_user["user_id"],
                so.warehouse_id,
                details={
                    "so_id": so_id, "sku": line.sku,
                    "released_quantity": released,
                    "reason": "line_deleted",
                },
            )

    g.db.execute(
        text("DELETE FROM sales_order_lines WHERE so_line_id = :sol_id"),
        {"sol_id": so_line_id},
    )

    write_audit_log(
        g.db,
        ACTION_SO_LINE_REMOVED,
        "SO_LINE",
        so_line_id,
        g.current_user["user_id"],
        so.warehouse_id,
        details={
            "so_id": so_id, "sku": line.sku,
            "quantity_ordered": line.quantity_ordered,
        },
    )
    g.db.commit()
    return jsonify({
        "so_line_id": so_line_id, "deleted": True,
        "released_allocation": released,
    })


@admin_bp.route("/short-picks", methods=["GET"])
@require_auth
@require_admin_or_page_permission("sales-orders")
@with_db
def get_short_picks():
    days = request.args.get("days", 30, type=int)
    warehouse_id = request.args.get("warehouse_id", type=int)
    wh_clause = "AND a.warehouse_id = :wid" if warehouse_id else ""
    params = {"days": days}
    if warehouse_id:
        params["wid"] = warehouse_id

    params["action_type"] = ACTION_PICK
    rows = g.db.execute(
        text(f"""
            SELECT a.log_id, a.user_id, a.created_at,
                   a.details->>'sku' AS sku,
                   (a.details->>'quantity_to_pick')::int AS qty_expected,
                   (a.details->>'quantity_picked')::int AS qty_picked,
                   (a.details->>'shortage')::int AS shortage,
                   b.bin_code,
                   a.details->>'batch_id' AS batch_id
            FROM audit_log a
            LEFT JOIN bins b ON b.bin_id = (a.details->>'bin_id')::int
            WHERE a.action_type = :action_type
              AND a.details->>'type' = 'SHORT_PICK'
              AND a.created_at >= NOW() - make_interval(days => :days)
              {wh_clause}
            ORDER BY a.created_at DESC
            LIMIT 100
        """),
        params,
    ).fetchall()

    return jsonify({
        "short_picks": [
            {
                "log_id": r.log_id,
                "user": r.user_id,
                "sku": r.sku,
                "qty_expected": r.qty_expected,
                "qty_picked": r.qty_picked,
                "shortage": r.shortage,
                "bin_code": r.bin_code,
                "batch_id": r.batch_id,
                "timestamp": r.created_at.isoformat() if r.created_at else None,
            }
            for r in rows
        ],
        "total": len(rows),
    })
