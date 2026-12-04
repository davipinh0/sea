from datetime import datetime, timezone
from typing import Any, Dict, Optional

from flask import g, has_request_context
from sqlalchemy import text

from constants import (
    ACTION_RECEIVE_CANCEL,
    PO_OPEN,
    PO_PARTIAL,
    PO_RECEIVED,
    POL_PARTIAL,
    POL_PENDING,
    POL_RECEIVED,
)
from services.audit_service import write_audit_log
from services.events_service import (
    emit_event,
    get_user_external_id,
)


class UnreceiveError(Exception):

    def __init__(self, message: str, kind: str, **context):
        super().__init__(message)
        self.kind = kind
        self.context = context


def recompute_po_status(db, po_id: int) -> str:
    db.execute(
        text(
            """
            UPDATE purchase_order_lines
               SET status = CASE
                       WHEN quantity_received = 0 THEN :pol_pending
                       WHEN quantity_received >= quantity_ordered THEN :pol_received
                       ELSE :pol_partial
                   END
             WHERE po_id = :pid
            """
        ),
        {
            "pid": po_id,
            "pol_pending": POL_PENDING,
            "pol_received": POL_RECEIVED,
            "pol_partial": POL_PARTIAL,
        },
    )
    lines = db.execute(
        text(
            "SELECT quantity_received, quantity_ordered "
            "  FROM purchase_order_lines WHERE po_id = :pid"
        ),
        {"pid": po_id},
    ).fetchall()
    if lines and all(ln.quantity_received >= ln.quantity_ordered for ln in lines):
        new_status = PO_RECEIVED
    elif any(ln.quantity_received > 0 for ln in lines):
        new_status = PO_PARTIAL
    else:
        new_status = PO_OPEN
    db.execute(
        text("UPDATE purchase_orders SET status = :s WHERE po_id = :pid"),
        {"s": new_status, "pid": po_id},
    )
    return new_status


def record_unreceive(
    db,
    *,
    receipt_id: int,
    username: str,
    reason: Optional[str] = None,
) -> Dict[str, Any]:
    receipt = db.execute(
        text(
            "SELECT receipt_id, external_id, po_id, po_line_id, "
            "       item_id, bin_id, warehouse_id, quantity_received, "
            "       lot_number, serial_number "
            "  FROM item_receipts WHERE receipt_id = :rid FOR UPDATE"
        ),
        {"rid": receipt_id},
    ).fetchone()
    if receipt is None:
        raise UnreceiveError(
            f"receipt {receipt_id} not found", kind="not_found",
        )
    if receipt.po_id is None:
        raise UnreceiveError(
            "this receipt is an RMA goods-in row, not a PO receipt",
            kind="not_a_po_receipt",
            receipt_id=receipt_id,
        )

    qty_to_reverse = receipt.quantity_received

    lot_clause = " AND lot_number = :lot" if receipt.lot_number else ""
    lot_params = {"lot": receipt.lot_number} if receipt.lot_number else {}

    warehouse_available = db.execute(
        text(
            "SELECT COALESCE("
            "  SUM(GREATEST(0, quantity_on_hand - quantity_allocated)), 0"
            ") AS avail "
            "  FROM inventory "
            " WHERE item_id = :iid AND warehouse_id = :wid" + lot_clause
        ),
        {"iid": receipt.item_id, "wid": receipt.warehouse_id, **lot_params},
    ).scalar()
    if warehouse_available < qty_to_reverse:
        raise UnreceiveError(
            (
                f"warehouse {receipt.warehouse_id} has only "
                f"{warehouse_available} available of this item but the "
                f"receipt is for {qty_to_reverse}. The goods may have "
                f"been picked or shipped; adjust inventory before "
                f"unreceiving."
            ),
            kind="insufficient_available",
            warehouse_available=int(warehouse_available),
            receipt_quantity=qty_to_reverse,
        )

    bin_decrements: list[dict] = []
    remaining = qty_to_reverse

    orig = db.execute(
        text(
            "SELECT inventory_id, "
            "       GREATEST(0, quantity_on_hand - quantity_allocated) AS avail "
            "  FROM inventory "
            " WHERE item_id = :iid AND bin_id = :bid AND warehouse_id = :wid "
            + lot_clause +
            " FOR UPDATE"
        ),
        {
            "iid": receipt.item_id,
            "bid": receipt.bin_id,
            "wid": receipt.warehouse_id,
            **lot_params,
        },
    ).fetchone()
    if orig is not None and orig.avail > 0:
        take = min(remaining, int(orig.avail))
        db.execute(
            text(
                "UPDATE inventory "
                "   SET quantity_on_hand = quantity_on_hand - :d, "
                "       updated_at = NOW() "
                " WHERE inventory_id = :id"
            ),
            {"d": take, "id": orig.inventory_id},
        )
        bin_decrements.append({"bin_id": receipt.bin_id, "quantity": take})
        remaining -= take

    if remaining > 0:
        other_invs = db.execute(
            text(
                "SELECT inventory_id, bin_id, "
                "       GREATEST(0, quantity_on_hand - quantity_allocated) AS avail "
                "  FROM inventory "
                " WHERE item_id = :iid AND warehouse_id = :wid "
                "   AND bin_id <> :origbid "
                "   AND quantity_on_hand - quantity_allocated > 0 "
                + lot_clause +
                " ORDER BY (quantity_on_hand - quantity_allocated) DESC, bin_id ASC "
                " FOR UPDATE"
            ),
            {
                "iid": receipt.item_id,
                "wid": receipt.warehouse_id,
                "origbid": receipt.bin_id,
                **lot_params,
            },
        ).fetchall()
        for inv in other_invs:
            if remaining <= 0:
                break
            take = min(remaining, int(inv.avail))
            if take <= 0:
                continue
            db.execute(
                text(
                    "UPDATE inventory "
                    "   SET quantity_on_hand = quantity_on_hand - :d, "
                    "       updated_at = NOW() "
                    " WHERE inventory_id = :id"
                ),
                {"d": take, "id": inv.inventory_id},
            )
            bin_decrements.append({"bin_id": inv.bin_id, "quantity": take})
            remaining -= take

    if remaining > 0:
        raise UnreceiveError(
            "warehouse pool drained mid-walk; rolling back",
            kind="insufficient_available",
            warehouse_available=qty_to_reverse - remaining,
            receipt_quantity=qty_to_reverse,
        )

    db.execute(
        text(
            """
            UPDATE purchase_order_lines
               SET quantity_received = GREATEST(0, quantity_received - :qty)
             WHERE po_line_id = :plid
            """
        ),
        {"qty": qty_to_reverse, "plid": receipt.po_line_id},
    )

    db.execute(
        text("DELETE FROM item_receipts WHERE receipt_id = :rid"),
        {"rid": receipt_id},
    )

    new_po_status = recompute_po_status(db, receipt.po_id)

    write_audit_log(
        db,
        action_type=ACTION_RECEIVE_CANCEL,
        entity_type="PO",
        entity_id=receipt.po_id,
        user_id=username,
        warehouse_id=receipt.warehouse_id,
        details={
            "source": "admin_unreceive",
            "receipt_id": receipt_id,
            "receipt_external_id": str(receipt.external_id),
            "po_line_id": receipt.po_line_id,
            "item_id": receipt.item_id,
            "quantity_reversed": qty_to_reverse,
            "bin_decrements": bin_decrements,
            "reason": reason,
        },
    )

    if has_request_context():
        po = db.execute(
            text("SELECT external_id FROM purchase_orders WHERE po_id = :pid"),
            {"pid": receipt.po_id},
        ).fetchone()
        item = db.execute(
            text("SELECT external_id FROM items WHERE item_id = :iid"),
            {"iid": receipt.item_id},
        ).fetchone()
        po_external_id_str = str(po.external_id)
        emit_event(
            db,
            event_type="receipt.cancelled",
            event_version=1,
            aggregate_type="item_receipt",
            aggregate_id=receipt_id,
            aggregate_external_id=receipt.external_id,
            warehouse_id=receipt.warehouse_id,
            source_txn_id=g.source_txn_id,
            payload={
                "receipt_external_id": str(receipt.external_id),
                "po_external_id": po_external_id_str,
                "lines": [
                    {
                        "item_external_id": str(item.external_id),
                        "quantity_reversed": qty_to_reverse,
                        "lot_number": receipt.lot_number,
                        "serial_number": receipt.serial_number,
                    }
                ],
                "cancelled_by_user_external_id": get_user_external_id(db, username),
                "cancelled_at": (
                    datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
                ),
                "reason": reason,
            },
        )

    return {
        "receipt_id": receipt_id,
        "po_id": receipt.po_id,
        "po_status": new_po_status,
        "quantity_reversed": qty_to_reverse,
        "bin_decrements": bin_decrements,
    }
