import uuid
from datetime import datetime, timezone

from flask import Blueprint, g, jsonify, request
from sqlalchemy import text

from constants import (
    PO_OPEN, PO_PARTIAL, PO_RECEIVED, PO_CLOSED,
    POL_PENDING, POL_PARTIAL, POL_RECEIVED,
    ACTION_RECEIVE, ACTION_RECEIVE_CANCEL,
)
from middleware.auth_middleware import require_auth, require_step_up, warehouse_scope_clause
from middleware.db import with_db
from schemas.receiving import CancelReceivingRequest, ReceiveItemsRequest
from services import notification_service, sea_service
from services.audit_service import write_audit_log
from services.events_service import emit_event, get_user_external_id, resolve_source_external_id
from services.inventory_service import (
    add_inventory,
    release_satisfiable_backorders,
    RELEASE_SOURCE_RECEIPT,
)
from services.webhook_dispatcher.backorder_notifier import (
    dispatch_backorder_notification,
)
from utils.validation import validate_body

receiving_bp = Blueprint("receiving", __name__)


@receiving_bp.route("/po/<barcode>")
@require_auth
@with_db
def lookup_po(barcode):
    scope_clause, scope_params = warehouse_scope_clause("warehouse_id")
    po = g.db.execute(
        text(
            f"""
            SELECT po_id, po_number, po_barcode, vendor_name, vendor_id,
                   status, expected_date, warehouse_id, notes, created_at,
                   received_at, created_by, order_type, sea_document
            FROM purchase_orders
            WHERE (po_barcode = :barcode OR po_number = :barcode)
              {scope_clause}
            LIMIT 1
            """
        ),
        {"barcode": barcode, **scope_params},
    ).fetchone()

    if not po:
        return jsonify({"error": "Pedido de compra não encontrado"}), 404

    if po.status == PO_CLOSED:
        return jsonify({"error": "O pedido de compra está fechado"}), 400

    lines = g.db.execute(
        text(
            """
            SELECT pol.po_line_id, pol.line_number, pol.item_id,
                   i.sku, i.item_name,
                   pol.quantity_ordered, pol.quantity_received,
                   (pol.quantity_ordered - pol.quantity_received) AS quantity_remaining,
                   pol.status
            FROM purchase_order_lines pol
            JOIN items i ON i.item_id = pol.item_id
            WHERE pol.po_id = :po_id
            ORDER BY pol.line_number
            """
        ),
        {"po_id": po.po_id},
    ).fetchall()

    return jsonify({
        "purchase_order": {
            "po_id": po.po_id,
            "po_number": po.po_number,
            "po_barcode": po.po_barcode,
            "vendor_name": po.vendor_name,
            "status": po.status,
            "expected_date": po.expected_date.isoformat() if po.expected_date else None,
            "warehouse_id": po.warehouse_id,
            "notes": po.notes,
            "created_at": po.created_at.isoformat() if po.created_at else None,
            "order_type": po.order_type,
            "sea_document": po.sea_document,
        },
        "lines": [
            {
                "po_line_id": l.po_line_id,
                "line_number": l.line_number,
                "item_id": l.item_id,
                "sku": l.sku,
                "item_name": l.item_name,
                "quantity_ordered": l.quantity_ordered,
                "quantity_received": l.quantity_received,
                "quantity_remaining": l.quantity_remaining,
                "status": l.status,
            }
            for l in lines
        ],
    })


@receiving_bp.route("/receive", methods=["POST"])
@require_auth
@require_step_up("recebimento")
@validate_body(ReceiveItemsRequest)
@with_db
def receive_items(validated):
    po_id = validated.po_id
    items = validated.items

    scope_clause, scope_params = warehouse_scope_clause("warehouse_id")
    po = g.db.execute(
        text(
            f"""
            SELECT po_id, po_number, status, warehouse_id, external_id, order_type,
                   sea_document
            FROM purchase_orders
            WHERE po_id = :po_id {scope_clause}
            FOR UPDATE
            """
        ),
        {"po_id": po_id, **scope_params},
    ).fetchone()

    if not po:
        return jsonify({"error": "Pedido de compra não encontrado"}), 404

    if po.status not in (PO_OPEN, PO_PARTIAL):
        return jsonify({"error": f"O status do pedido de compra é {po.status}, não é possível receber"}), 400

    warehouse_id = po.warehouse_id
    username = g.current_user["username"]
    receipt_ids = []
    warnings = []
    _deferred_notifications: list = []

    po_external_id = (
        resolve_source_external_id(g.db, "purchase_order", po.external_id)
        or str(po.external_id)
    )
    completed_by_user_external_id = get_user_external_id(g.db, username)

    _item_external_id_cache: dict = {}

    _validated_bin_warehouse: dict = {}

    _pending_audit_rows: list = []

    for item_entry in items:
        item_id = item_entry.item_id
        quantity = item_entry.quantity
        bin_id = item_entry.bin_id
        lot_number = item_entry.lot_number
        if po.sea_document:
            lot_number = po.po_number
        serial_number = item_entry.serial_number
        notes = item_entry.notes

        if bin_id not in _validated_bin_warehouse:
            bin_row = g.db.execute(
                text("SELECT bin_id, warehouse_id FROM bins WHERE bin_id = :bin_id"),
                {"bin_id": bin_id},
            ).fetchone()
            if not bin_row:
                return jsonify({"error": f"Endereço {bin_id} não encontrado"}), 404
            if bin_row.warehouse_id != warehouse_id:
                return jsonify({"error": f"O endereço {bin_id} não pertence ao armazém deste PC"}), 400
            _validated_bin_warehouse[bin_id] = bin_row.warehouse_id

        po_line = g.db.execute(
            text(
                """
                SELECT po_line_id, line_number, quantity_ordered, quantity_received
                FROM purchase_order_lines
                WHERE po_id = :po_id AND item_id = :item_id
                LIMIT 1
                FOR UPDATE
                """
            ),
            {"po_id": po_id, "item_id": item_id},
        ).fetchone()

        if not po_line:
            return jsonify({"error": f"O material {item_id} não está no PC {po_id}"}), 400

        remaining = po_line.quantity_ordered - po_line.quantity_received
        if quantity > remaining:
            over_receipt_row = g.db.execute(
                text("SELECT value FROM app_settings WHERE key = 'allow_over_receipt'")
            ).fetchone()
            if not over_receipt_row or over_receipt_row.value != "true":
                return jsonify({
                    "error": f"Recebimento acima do pedido não permitido na linha {po_line.line_number}: solicitado {quantity}, mas restam apenas {remaining}. Ative 'allow_over_receipt' nas Configurações para permitir."
                }), 400
            warnings.append(
                f"Over-receipt on line {po_line.line_number}: received {quantity} but only {remaining} remaining"
            )

        result = g.db.execute(
            text(
                """
                INSERT INTO item_receipts (po_id, po_line_id, item_id, quantity_received, bin_id,
                                           warehouse_id, lot_number, serial_number, received_by, notes, external_id)
                VALUES (:po_id, :po_line_id, :item_id, :quantity, :bin_id,
                        :warehouse_id, :lot_number, :serial_number, :received_by, :notes, :ext_id)
                RETURNING receipt_id, external_id, received_at
                """
            ),
            {
                "po_id": po_id,
                "po_line_id": po_line.po_line_id,
                "item_id": item_id,
                "quantity": quantity,
                "bin_id": bin_id,
                "warehouse_id": warehouse_id,
                "lot_number": lot_number,
                "serial_number": serial_number,
                "received_by": username,
                "notes": notes,
                "ext_id": str(uuid.uuid4()),
            },
        )
        receipt_row = result.fetchone()
        receipt_id = receipt_row.receipt_id
        receipt_external_id = receipt_row.external_id
        receipt_at = receipt_row.received_at
        receipt_ids.append(receipt_id)

        if item_id in _item_external_id_cache:
            item_external_id = _item_external_id_cache[item_id]
        else:
            item_row = g.db.execute(
                text("SELECT external_id FROM items WHERE item_id = :iid"),
                {"iid": item_id},
            ).fetchone()
            item_canonical = item_row.external_id if item_row else None
            item_external_id = (
                resolve_source_external_id(g.db, "item", item_canonical)
                or (str(item_canonical) if item_canonical else None)
            )
            _item_external_id_cache[item_id] = item_external_id

        new_qty_received = po_line.quantity_received + quantity
        new_line_status = POL_RECEIVED if new_qty_received >= po_line.quantity_ordered else POL_PARTIAL
        g.db.execute(
            text(
                """
                UPDATE purchase_order_lines
                SET quantity_received = :qty, status = :status
                WHERE po_line_id = :po_line_id
                """
            ),
            {"qty": new_qty_received, "status": new_line_status, "po_line_id": po_line.po_line_id},
        )

        add_inventory(g.db, item_id, bin_id, warehouse_id, quantity, lot_number)

        _pending_audit_rows.append(
            {
                "quantity_ordered": po_line.quantity_ordered,
                "quantity_received_before": po_line.quantity_received,
                "quantity": quantity,
                "item_id": item_id,
                "bin_id": bin_id,
                "receipt_id": receipt_id,
            }
        )

        emit_event(
            g.db,
            event_type="receipt.completed",
            event_version=1,
            aggregate_type="item_receipt",
            aggregate_id=receipt_id,
            aggregate_external_id=receipt_external_id,
            warehouse_id=warehouse_id,
            source_txn_id=g.source_txn_id,
            payload={
                "receipt_external_id": str(receipt_external_id),
                "po_external_id": po_external_id,
                "lines": [
                    {
                        "item_external_id": item_external_id,
                        "quantity_received": quantity,
                        "lot_number": lot_number,
                        "serial_number": serial_number,
                    }
                ],
                "completed_by_user_external_id": completed_by_user_external_id,
                "completed_at": receipt_at.astimezone(timezone.utc).isoformat().replace("+00:00", "Z"),
            },
        )

        release_satisfiable_backorders(
            g.db,
            warehouse_id=warehouse_id,
            item_id=item_id,
            source_txn_id=g.source_txn_id,
            deferred_notifications=_deferred_notifications,
            source=RELEASE_SOURCE_RECEIPT,
        )

    for audit_details in _pending_audit_rows:
        write_audit_log(
            g.db,
            action_type=ACTION_RECEIVE,
            entity_type="PO",
            entity_id=po_id,
            user_id=username,
            warehouse_id=warehouse_id,
            details=audit_details,
        )

    all_lines = g.db.execute(
        text("SELECT status FROM purchase_order_lines WHERE po_id = :po_id"),
        {"po_id": po_id},
    ).fetchall()

    if all(l.status == POL_RECEIVED for l in all_lines):
        g.db.execute(
            text("UPDATE purchase_orders SET status = :status, received_at = NOW() WHERE po_id = :po_id"),
            {"po_id": po_id, "status": PO_RECEIVED},
        )
        po_status = PO_RECEIVED
    else:
        g.db.execute(
            text("UPDATE purchase_orders SET status = :status WHERE po_id = :po_id"),
            {"po_id": po_id, "status": PO_PARTIAL},
        )
        po_status = PO_PARTIAL

    sea_service.notify_receipt(g.db, po, receipt_ids, username)

    g.db.commit()
    notification_service.dispatch(g.db)

    for event_type, payload, wid in _deferred_notifications:
        dispatch_backorder_notification(
            event_type=event_type,
            payload=payload,
            warehouse_id=wid,
        )

    return jsonify({
        "message": "Recebimento registrado com sucesso",
        "receipt_ids": receipt_ids,
        "po_status": po_status,
        "warnings": warnings,
    })


@receiving_bp.route("/cancel", methods=["POST"])
@require_auth
@validate_body(CancelReceivingRequest)
@with_db
def cancel_receiving(validated):
    receipt_ids = validated.receipt_ids
    if not receipt_ids:
        return jsonify({"message": "Nada a cancelar"}), 200

    username = g.current_user["username"]
    reversed_count = 0

    po_ids = set()
    po_ids.add(validated.po_id)

    scope_clause, scope_params = warehouse_scope_clause("warehouse_id")

    mismatched = g.db.execute(
        text(
            f"""
            SELECT receipt_id, po_id FROM item_receipts
             WHERE receipt_id = ANY(:rids)
               AND po_id != :po_id
               {scope_clause}
             LIMIT 20
            """
        ),
        {"rids": receipt_ids, "po_id": validated.po_id, **scope_params},
    ).fetchall()
    if mismatched:
        return jsonify({
            "error": (
                "receipt_ids abrangem vários pedidos de compra; cancelamento cruzado recusado. Cancele um PC por vez."
            ),
            "po_id": validated.po_id,
            "mismatched_receipt_ids": [r.receipt_id for r in mismatched],
        }), 400

    lot_rows = g.db.execute(
        text(
            f"""
            SELECT item_id, bin_id, warehouse_id, lot_number,
                   SUM(quantity_received) AS qty
              FROM item_receipts
             WHERE receipt_id = ANY(:rids) AND lot_number IS NOT NULL
               {scope_clause}
             GROUP BY item_id, bin_id, warehouse_id, lot_number
            """
        ),
        {"rids": receipt_ids, **scope_params},
    ).fetchall()
    for lr in sorted(lot_rows, key=lambda r: (r.item_id, r.bin_id, r.lot_number)):
        inv = g.db.execute(
            text("""
                SELECT quantity_on_hand - quantity_allocated AS free
                  FROM inventory
                 WHERE item_id = :iid AND bin_id = :bid AND warehouse_id = :wid
                   AND lot_number = :lot
                 FOR UPDATE
            """),
            {"iid": lr.item_id, "bid": lr.bin_id, "wid": lr.warehouse_id, "lot": lr.lot_number},
        ).fetchone()
        if inv is None or inv.free < lr.qty:
            return jsonify({
                "error": (
                    f"Não é possível cancelar o recebimento do lote {lr.lot_number}: "
                    "o material já foi armazenado, reservado ou retirado."
                ),
                "user_facing": True,
            }), 409

    reversed_by_warehouse: dict[int, list[int]] = {}
    for rid in receipt_ids:
        receipt = g.db.execute(
            text(
                f"""
                SELECT receipt_id, po_id, po_line_id, item_id, quantity_received,
                       bin_id, warehouse_id, lot_number
                FROM item_receipts
                WHERE receipt_id = :rid {scope_clause}
                """
            ),
            {"rid": rid, **scope_params},
        ).fetchone()
        if not receipt:
            continue

        po_ids.add(receipt.po_id)
        reversed_by_warehouse.setdefault(receipt.warehouse_id, []).append(rid)

        g.db.execute(
            text("""
                UPDATE inventory SET quantity_on_hand = GREATEST(0, quantity_on_hand - :qty)
                WHERE item_id = :iid AND bin_id = :bid AND warehouse_id = :wid
                  AND lot_number IS NOT DISTINCT FROM :lot
            """),
            {"qty": receipt.quantity_received, "iid": receipt.item_id, "bid": receipt.bin_id,
             "wid": receipt.warehouse_id, "lot": receipt.lot_number},
        )

        g.db.execute(
            text("""
                UPDATE purchase_order_lines
                SET quantity_received = GREATEST(0, quantity_received - :qty),
                    status = CASE WHEN GREATEST(0, quantity_received - :qty) = 0 THEN :pol_pending
                                  WHEN GREATEST(0, quantity_received - :qty) >= quantity_ordered THEN :pol_received
                                  ELSE :pol_partial END
                WHERE po_line_id = :plid
            """),
            {"qty": receipt.quantity_received, "plid": receipt.po_line_id,
             "pol_pending": POL_PENDING, "pol_received": POL_RECEIVED, "pol_partial": POL_PARTIAL},
        )

        g.db.execute(text("DELETE FROM item_receipts WHERE receipt_id = :rid"), {"rid": rid})

        reversed_count += 1

    for pid in po_ids:
        all_lines = g.db.execute(
            text("SELECT quantity_received, quantity_ordered FROM purchase_order_lines WHERE po_id = :pid"),
            {"pid": pid},
        ).fetchall()
        if all(l.quantity_received >= l.quantity_ordered for l in all_lines):
            new_status = PO_RECEIVED
        elif any(l.quantity_received > 0 for l in all_lines):
            new_status = PO_PARTIAL
        else:
            new_status = PO_OPEN
        g.db.execute(
            text("UPDATE purchase_orders SET status = :status WHERE po_id = :pid"),
            {"status": new_status, "pid": pid},
        )

    for wh_id, rids in reversed_by_warehouse.items():
        write_audit_log(
            g.db,
            action_type=ACTION_RECEIVE_CANCEL,
            entity_type="PO",
            entity_id=validated.po_id or 0,
            user_id=username,
            warehouse_id=wh_id,
            details={"reversed_receipts": len(rids), "receipt_ids": rids},
        )

    g.db.commit()
    return jsonify({"message": f"{reversed_count} recebimento(s) cancelado(s)", "reversed": reversed_count})
