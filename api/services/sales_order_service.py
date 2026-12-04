import uuid
from datetime import datetime, timezone
from typing import Any, Dict, Optional

from flask import g, has_request_context
from sqlalchemy import text

from constants import (
    ACTION_CANCEL,
    ACTION_PICK,
    ACTION_SO_PICK_RELEASED,
    ACTION_SO_STATUS_REVERTED,
    ACTION_SO_UNPACKED,
    ACTION_SO_UNSHIPPED,
    BATCH_COMPLETED,
    CANCEL_REASON_PARENT_CANCELLED,
    ORDER_TYPE_BACKORDER,
    ORDER_TYPE_RETURN,
    ORDER_TYPE_SO_SUFFIX,
    order_type_allows_fulfillment_ops,
    ACTION_RETURN_RECEIVE,
    ACTION_RETURN_VOID,
    RMA_STATUS_PARTIALLY_RECEIVED,
    RMA_STATUS_RECEIVED,
    SO_CANCELLED,
    SO_OPEN,
    SO_PACKED,
    SO_PICKED,
    SO_SHIPPED,
    TASK_PENDING,
    TASK_PICKED,
    TASK_RELEASED,
)
from services.audit_service import write_audit_log
from services.events_service import emit_event, get_user_external_id
from services.inventory_service import add_inventory


ALLOWED_SOURCES = ("admin", "inbound")


class CancelNotAllowed(Exception):

    def __init__(self, message: str, current_status: str):
        super().__init__(message)
        self.current_status = current_status


def mint_child_so_number(
    db, *, parent_so_id: int, parent_so_number: str, order_type: str
) -> str:
    try:
        suffix = ORDER_TYPE_SO_SUFFIX[order_type]
    except KeyError:
        raise ValueError(
            f"order_type {order_type!r} has no so_number suffix"
        ) from None
    existing = db.execute(
        text(
            "SELECT COUNT(*) FROM sales_orders "
            "WHERE parent_so_id = :pid AND order_type = :ot"
        ),
        {"pid": parent_so_id, "ot": order_type},
    ).scalar()
    if not existing:
        return f"{parent_so_number}-{suffix}"
    return f"{parent_so_number}-{suffix}-{existing + 1}"


def create_rma(db, *, original_so_id: int, lines, created_by: str, memo=None) -> dict:
    orig = db.execute(
        text(
            "SELECT so_number, warehouse_id, order_source "
            "FROM sales_orders WHERE so_id = :sid"
        ),
        {"sid": original_so_id},
    ).fetchone()
    if orig is None:
        raise ValueError(f"original SO {original_so_id} not found")

    so_number = mint_child_so_number(
        db,
        parent_so_id=original_so_id,
        parent_so_number=orig.so_number,
        order_type=ORDER_TYPE_RETURN,
    )
    clean_memo = (memo or "").strip() or None
    row = db.execute(
        text(
            """
            INSERT INTO sales_orders (
                so_number, so_barcode, status, warehouse_id,
                order_source, order_type, parent_so_id, created_by, external_id,
                memo
            ) VALUES (
                :so_number, :so_number, 'OPEN', :wh_id,
                :order_source, :order_type, :parent_so_id, :created_by,
                :external_id, :memo
            )
            RETURNING so_id
            """
        ),
        {
            "so_number":    so_number,
            "wh_id":        orig.warehouse_id,
            "order_source": orig.order_source,
            "order_type":   ORDER_TYPE_RETURN,
            "parent_so_id": original_so_id,
            "created_by":   created_by,
            "external_id":  str(uuid.uuid4()),
            "memo":         clean_memo,
        },
    ).fetchone()
    rma_so_id = row.so_id

    for idx, ln in enumerate(lines):
        db.execute(
            text(
                """
                INSERT INTO sales_order_lines (
                    so_id, item_id, quantity_ordered, quantity_allocated,
                    quantity_picked, quantity_packed, quantity_shipped,
                    line_number, status, original_so_line_id
                ) VALUES (
                    :so_id, :item_id, :qty, 0,
                    0, 0, 0,
                    :line_number, 'OPEN', :original_so_line_id
                )
                """
            ),
            {
                "so_id":               rma_so_id,
                "item_id":             ln["item_id"],
                "qty":                 ln["quantity"],
                "line_number":         idx + 1,
                "original_so_line_id": ln.get("original_so_line_id"),
            },
        )
    return {"so_id": rma_so_id, "so_number": so_number}


def receive_rma(
    db,
    *,
    rma_so_id: int,
    item_id: int,
    quantity: int,
    warehouse_id: int,
    bin_id: int,
    received_by: str,
    received_by_external_id: str,
    source_txn_id,
    notes: str | None = None,
    idempotency_key: str | None = None,
) -> dict:
    from services.audit_service import write_audit_log
    from services.events_service import emit_event, resolve_source_external_id
    from services.inventory_service import add_inventory

    rma = db.execute(
        text(
            "SELECT so_number, external_id, parent_so_id "
            "FROM sales_orders WHERE so_id = :sid AND order_type = :ot"
        ),
        {"sid": rma_so_id, "ot": ORDER_TYPE_RETURN},
    ).fetchone()
    if rma is None:
        raise ValueError(f"RMA {rma_so_id} not found or not a return SO")
    line = db.execute(
        text(
            "SELECT so_line_id, quantity_ordered, quantity_received "
            "FROM sales_order_lines WHERE so_id = :sid AND item_id = :iid"
        ),
        {"sid": rma_so_id, "iid": item_id},
    ).fetchone()
    if line is None:
        raise ValueError(f"item {item_id} is not on RMA {rma_so_id}")

    if idempotency_key:
        prior = db.execute(
            text("SELECT receipt_id FROM item_receipts WHERE external_id = :ext"),
            {"ext": idempotency_key},
        ).fetchone()
        if prior:
            status_row = db.execute(
                text("SELECT status FROM sales_orders WHERE so_id = :sid"),
                {"sid": rma_so_id},
            ).fetchone()
            return {
                "receipt_id": prior.receipt_id,
                "status": status_row.status if status_row else None,
                "replayed": True,
            }

    remaining = int(line.quantity_ordered) - int(line.quantity_received)
    if quantity > remaining:
        raise ValueError(
            f"cannot receive {quantity} of item {item_id}: only {remaining} of "
            f"{line.quantity_ordered} remain on RMA {rma_so_id}"
        )

    binrow = db.execute(
        text("SELECT warehouse_id FROM bins WHERE bin_id = :bid"),
        {"bid": bin_id},
    ).fetchone()
    if binrow is None:
        raise ValueError(f"bin {bin_id} not found")
    if int(binrow.warehouse_id) != int(warehouse_id):
        raise ValueError(
            f"bin {bin_id} belongs to warehouse {binrow.warehouse_id}, not {warehouse_id}"
        )

    receipt = db.execute(
        text(
            """
            INSERT INTO item_receipts (
                so_id, so_line_id, item_id, quantity_received,
                bin_id, warehouse_id, received_by, notes, external_id
            ) VALUES (
                :so_id, :so_line_id, :item_id, :qty,
                :bin_id, :wh_id, :rcv, :notes, :ext
            )
            RETURNING receipt_id, external_id, received_at
            """
        ),
        {
            "so_id": rma_so_id, "so_line_id": line.so_line_id, "item_id": item_id,
            "qty": quantity, "bin_id": bin_id, "wh_id": warehouse_id,
            "rcv": received_by, "notes": notes,
            "ext": idempotency_key or str(uuid.uuid4()),
        },
    ).fetchone()

    add_inventory(db, item_id, bin_id, warehouse_id, quantity, None)

    db.execute(
        text(
            "UPDATE sales_order_lines "
            "SET quantity_received = quantity_received + :q WHERE so_line_id = :lid"
        ),
        {"q": quantity, "lid": line.so_line_id},
    )

    open_lines = db.execute(
        text(
            "SELECT COUNT(*) FROM sales_order_lines "
            "WHERE so_id = :sid AND quantity_received < quantity_ordered"
        ),
        {"sid": rma_so_id},
    ).scalar()
    new_status = (
        RMA_STATUS_RECEIVED if open_lines == 0 else RMA_STATUS_PARTIALLY_RECEIVED
    )
    db.execute(
        text("UPDATE sales_orders SET status = :st WHERE so_id = :sid"),
        {"st": new_status, "sid": rma_so_id},
    )

    write_audit_log(
        db,
        action_type=ACTION_RETURN_RECEIVE,
        entity_type="SO",
        entity_id=rma_so_id,
        user_id=received_by,
        warehouse_id=warehouse_id,
        details={
            "item_id": item_id,
            "quantity": quantity,
            "bin_id": bin_id,
            "receipt_id": receipt.receipt_id,
            "so_line_id": line.so_line_id,
            "rma_status": new_status,
        },
    )

    wh = db.execute(
        text("SELECT warehouse_code FROM warehouses WHERE warehouse_id = :w"),
        {"w": warehouse_id},
    ).fetchone()
    bn = db.execute(
        text("SELECT bin_code FROM bins WHERE bin_id = :b"),
        {"b": bin_id},
    ).fetchone()
    item_row = db.execute(
        text("SELECT external_id FROM items WHERE item_id = :i"),
        {"i": item_id},
    ).fetchone()
    item_external_id = (
        resolve_source_external_id(db, "item", item_row.external_id)
        or (str(item_row.external_id) if item_row else None)
    )
    parent_external_id = None
    if rma.parent_so_id:
        parent = db.execute(
            text("SELECT external_id FROM sales_orders WHERE so_id = :p"),
            {"p": rma.parent_so_id},
        ).fetchone()
        parent_external_id = str(parent.external_id) if parent else None

    emit_event(
        db,
        event_type="return.received",
        event_version=1,
        aggregate_type="item_receipt",
        aggregate_id=receipt.receipt_id,
        aggregate_external_id=receipt.external_id,
        warehouse_id=warehouse_id,
        source_txn_id=source_txn_id,
        payload={
            "receipt_external_id": str(receipt.external_id),
            "so_external_id": str(rma.external_id),
            "parent_so_external_id": parent_external_id,
            "warehouse_code": wh.warehouse_code,
            "bin_code": bn.bin_code,
            "lines": [
                {"item_external_id": item_external_id, "quantity_received": quantity}
            ],
            "received_by_user_external_id": received_by_external_id,
            "received_at": receipt.received_at.astimezone(timezone.utc)
            .isoformat()
            .replace("+00:00", "Z"),
        },
    )
    return {"receipt_id": receipt.receipt_id, "status": new_status}


def _get_default_receiving_bin(db) -> int:
    row = db.execute(
        text(
            "SELECT value FROM app_settings WHERE key = 'default_receiving_bin'"
        )
    ).fetchone()
    if not row or not row.value:
        raise RuntimeError(
            "default_receiving_bin app_setting is missing; cannot unwind "
            "PICKED/PACKED cancellation"
        )
    return int(row.value)


class ReturnVoidNotAllowed(Exception):

    def __init__(self, message: str, reason: str, current_status: Optional[str] = None):
        super().__init__(message)
        self.reason = reason
        self.current_status = current_status


def void_return_order(db, *, so_id: int, username: str) -> Dict[str, Any]:
    so = db.execute(
        text(
            "SELECT so_id, so_number, status, order_type, warehouse_id, "
            "       refund_so_id, voided_at "
            "  FROM sales_orders "
            " WHERE so_id = :sid "
            " FOR UPDATE"
        ),
        {"sid": so_id},
    ).fetchone()
    if so is None:
        raise ReturnVoidNotAllowed(
            "sales order not found", reason="not_found",
        )
    if so.voided_at is not None:
        return {
            "so_number": so.so_number,
            "audit_log_id": None,
            "already_voided": True,
        }
    if so.order_type != ORDER_TYPE_RETURN:
        raise ReturnVoidNotAllowed(
            "only return orders (RMAs) can be voided here",
            reason="not_a_return", current_status=so.status,
        )
    if so.status != SO_OPEN:
        raise ReturnVoidNotAllowed(
            "only an un-received (OPEN) return can be voided; this one has "
            "advanced past OPEN",
            reason="not_open", current_status=so.status,
        )
    received = db.execute(
        text("SELECT 1 FROM item_receipts WHERE so_id = :sid LIMIT 1"),
        {"sid": so_id},
    ).fetchone()
    if received is not None:
        raise ReturnVoidNotAllowed(
            "this return has received goods; voiding would strand the "
            "received inventory",
            reason="has_receipts", current_status=so.status,
        )
    if so.refund_so_id is not None:
        raise ReturnVoidNotAllowed(
            "this return is linked to a refund; resolve the refund first",
            reason="has_refund", current_status=so.status,
        )

    db.execute(
        text(
            "UPDATE sales_orders "
            "   SET voided_at = :ts, voided_by = :user "
            " WHERE so_id = :sid"
        ),
        {"ts": datetime.now(timezone.utc), "user": username, "sid": so_id},
    )

    audit_log_id = write_audit_log(
        db,
        action_type=ACTION_RETURN_VOID,
        entity_type="SO",
        entity_id=so_id,
        user_id=username,
        warehouse_id=so.warehouse_id,
        details={
            "so_number": so.so_number,
            "order_type": so.order_type,
            "pre_status": so.status,
        },
    )

    return {
        "so_number": so.so_number,
        "audit_log_id": audit_log_id,
        "already_voided": False,
    }


def cancel_sales_order(
    db,
    *,
    so_id: int,
    source: str,
    username: str,
) -> Dict[str, Any]:
    if source not in ALLOWED_SOURCES:
        raise ValueError(
            f"source must be one of {ALLOWED_SOURCES}; got {source!r}"
        )

    so = db.execute(
        text(
            "SELECT so_id, so_number, external_id, status, warehouse_id, "
            "       parent_so_id, order_type, cancellation_reason "
            "  FROM sales_orders "
            " WHERE so_id = :sid "
            " FOR UPDATE"
        ),
        {"sid": so_id},
    ).fetchone()
    if so is None:
        raise CancelNotAllowed(
            "sales order not found", current_status="UNKNOWN"
        )
    if so.status == SO_SHIPPED:
        raise CancelNotAllowed(
            "cannot cancel a SHIPPED order; void the ship via "
            "/api/v1/dockd/orders/<so>/void-ship first",
            current_status=so.status,
        )
    if so.status == SO_CANCELLED:
        return {
            "pre_status": SO_CANCELLED,
            "so_number": so.so_number,
            "audit_log_id": None,
            "deferred_notifications": [],
        }

    pre_status = so.status
    warehouse_id = so.warehouse_id

    if pre_status == SO_OPEN:
        _unwind_allocated(db, so_id)
    elif pre_status in (SO_PICKED, SO_PACKED):
        _unwind_picked_or_packed(db, so_id, warehouse_id)

    db.execute(
        text(
            "UPDATE sales_orders SET status = :status WHERE so_id = :sid"
        ),
        {"status": SO_CANCELLED, "sid": so_id},
    )

    audit_log_id = write_audit_log(
        db,
        action_type=ACTION_CANCEL,
        entity_type="SO",
        entity_id=so_id,
        user_id=username,
        warehouse_id=warehouse_id,
        details={
            "so_number": so.so_number,
            "pre_status": pre_status,
            "source": source,
        },
    )

    deferred_notifications = []
    if so.order_type == ORDER_TYPE_BACKORDER and has_request_context():
        parent_so_number = db.execute(
            text("SELECT so_number FROM sales_orders WHERE so_id = :sid"),
            {"sid": so.parent_so_id},
        ).scalar() if so.parent_so_id is not None else None

        reason_row = db.execute(
            text(
                "SELECT cancellation_reason FROM sales_orders "
                " WHERE so_id = :sid"
            ),
            {"sid": so_id},
        ).fetchone()
        reason = (reason_row.cancellation_reason if reason_row else None) or "other"

        cancelled_at = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
        user_external_id = get_user_external_id(db, username)
        cancelled_payload = {
            "backorder_so_external_id": str(so.external_id),
            "backorder_so_number": so.so_number,
            "parent_so_number": parent_so_number or "",
            "warehouse_id": warehouse_id,
            "cancellation_reason": reason,
            "cancelled_by_user_external_id": user_external_id,
            "cancelled_at": cancelled_at,
        }
        emit_event(
            db,
            event_type="backorder.cancelled",
            event_version=1,
            aggregate_type="sales_order",
            aggregate_id=so_id,
            aggregate_external_id=so.external_id,
            warehouse_id=warehouse_id,
            source_txn_id=g.source_txn_id,
            payload=cancelled_payload,
        )
        deferred_notifications.append(
            ("backorder.cancelled", cancelled_payload, warehouse_id)
        )

    if so.order_type != ORDER_TYPE_BACKORDER:
        children = db.execute(
            text(
                "SELECT so_id FROM sales_orders "
                " WHERE parent_so_id = :sid "
                "   AND order_type = :backorder "
                "   AND status NOT IN (:cancelled, :shipped)"
            ),
            {
                "sid": so_id,
                "backorder": ORDER_TYPE_BACKORDER,
                "cancelled": SO_CANCELLED,
                "shipped": SO_SHIPPED,
            },
        ).fetchall()
        for child in children:
            db.execute(
                text(
                    "UPDATE sales_orders "
                    "   SET cancellation_reason = :reason "
                    " WHERE so_id = :cid"
                ),
                {"reason": CANCEL_REASON_PARENT_CANCELLED, "cid": child.so_id},
            )
            child_result = cancel_sales_order(
                db, so_id=child.so_id, source=source, username=username,
            )
            deferred_notifications.extend(
                child_result.get("deferred_notifications", [])
            )

    return {
        "pre_status": pre_status,
        "so_number": so.so_number,
        "audit_log_id": audit_log_id,
        "deferred_notifications": deferred_notifications,
    }


def _unwind_allocated(db, so_id: int) -> None:
    lines = db.execute(
        text(
            "SELECT so_line_id, item_id, quantity_allocated "
            "  FROM sales_order_lines "
            " WHERE so_id = :sid AND quantity_allocated > 0"
        ),
        {"sid": so_id},
    ).fetchall()

    for line in lines:
        tasks = db.execute(
            text(
                "SELECT bin_id, quantity_to_pick FROM pick_tasks "
                " WHERE so_line_id = :sol_id AND status = :task_status"
            ),
            {"sol_id": line.so_line_id, "task_status": TASK_PENDING},
        ).fetchall()
        for task in tasks:
            db.execute(
                text(
                    "UPDATE inventory "
                    "   SET quantity_allocated = quantity_allocated - :qty "
                    " WHERE item_id = :iid AND bin_id = :bid"
                ),
                {
                    "qty": task.quantity_to_pick,
                    "iid": line.item_id,
                    "bid": task.bin_id,
                },
            )
        db.execute(
            text(
                "UPDATE sales_order_lines SET quantity_allocated = 0 "
                " WHERE so_line_id = :sol_id"
            ),
            {"sol_id": line.so_line_id},
        )

    db.execute(
        text("DELETE FROM pick_tasks WHERE so_id = :sid"),
        {"sid": so_id},
    )
    db.execute(
        text("DELETE FROM pick_batch_orders WHERE so_id = :sid"),
        {"sid": so_id},
    )


def _unwind_picked_or_packed(db, so_id: int, warehouse_id: int) -> None:
    receiving_bin_id = _get_default_receiving_bin(db)

    lines = db.execute(
        text(
            "SELECT so_line_id, item_id, quantity_picked "
            "  FROM sales_order_lines "
            " WHERE so_id = :sid AND quantity_picked > 0"
        ),
        {"sid": so_id},
    ).fetchall()

    for line in lines:
        add_inventory(
            db,
            item_id=line.item_id,
            bin_id=receiving_bin_id,
            warehouse_id=warehouse_id,
            quantity=line.quantity_picked,
            lot_number=None,
        )
        db.execute(
            text(
                "UPDATE sales_order_lines "
                "   SET quantity_picked = 0, "
                "       quantity_packed = 0, "
                "       status          = 'PENDING' "
                " WHERE so_line_id = :sol_id"
            ),
            {"sol_id": line.so_line_id},
        )

    db.execute(
        text("DELETE FROM pick_batch_orders WHERE so_id = :sid"),
        {"sid": so_id},
    )


_STATUS_ORDER = {
    SO_OPEN: 0,
    SO_PICKED: 1,
    SO_PACKED: 2,
    SO_SHIPPED: 3,
}


class RevertNotAllowed(Exception):

    def __init__(self, message: str, kind: str, **context):
        super().__init__(message)
        self.kind = kind
        self.context = context


def revert_sales_order_status(
    db,
    *,
    so_id: int,
    new_status: str,
    release_pick_task_ids: list,
    username: str,
) -> Dict[str, Any]:
    if new_status not in _STATUS_ORDER:
        raise RevertNotAllowed(
            f"unknown target status: {new_status!r}",
            kind="invalid_status",
        )

    so = db.execute(
        text(
            "SELECT so_id, so_number, status, warehouse_id, order_type, "
            "       tracking_number, carrier, shipped_at "
            "  FROM sales_orders WHERE so_id = :sid FOR UPDATE"
        ),
        {"sid": so_id},
    ).fetchone()
    if so is None:
        raise RevertNotAllowed(
            "sales order not found", kind="not_found",
        )
    if not order_type_allows_fulfillment_ops(so.order_type):
        raise RevertNotAllowed(
            "cannot release picked quantity on a return SO",
            kind="not_eligible",
            order_type=so.order_type,
        )
    if so.status == SO_CANCELLED:
        raise RevertNotAllowed(
            "cannot revert a cancelled order; reopen via the cancel-undo workflow",
            kind="cancelled",
            current_status=so.status,
        )

    cur_idx = _STATUS_ORDER.get(so.status)
    new_idx = _STATUS_ORDER[new_status]
    if cur_idx is None or new_idx > cur_idx:
        raise RevertNotAllowed(
            "target status must not be higher than current status",
            kind="not_backward",
            current_status=so.status,
            target_status=new_status,
        )

    need_unship = so.status == SO_SHIPPED and new_status != SO_SHIPPED
    need_unpack = cur_idx >= _STATUS_ORDER[SO_PACKED] and new_idx < _STATUS_ORDER[SO_PACKED]
    target_below_picked = new_idx < _STATUS_ORDER[SO_PICKED]

    pick_ids = list({int(x) for x in release_pick_task_ids or []})
    released_details = []

    if pick_ids:
        tasks = db.execute(
            text(
                "SELECT pick_task_id, so_line_id, item_id, bin_id, "
                "       quantity_to_pick, quantity_picked, status "
                "  FROM pick_tasks "
                " WHERE pick_task_id = ANY(:ids) AND so_id = :sid "
                " FOR UPDATE"
            ),
            {"ids": pick_ids, "sid": so_id},
        ).fetchall()
        found_ids = {t.pick_task_id for t in tasks}
        missing = [pid for pid in pick_ids if pid not in found_ids]
        if missing:
            raise RevertNotAllowed(
                f"pick_task(s) not found on this SO: {missing}",
                kind="pick_task_missing",
                missing_ids=missing,
            )
        wrong_state = [t.pick_task_id for t in tasks if t.status != TASK_PICKED]
        if wrong_state:
            raise RevertNotAllowed(
                f"pick_task(s) not in PICKED state: {wrong_state}",
                kind="pick_task_wrong_state",
                wrong_state_ids=wrong_state,
            )
        for t in tasks:
            qty_picked = int(t.quantity_picked or 0)
            qty_allocated = int(t.quantity_to_pick or 0)
            if qty_picked > 0:
                add_inventory(
                    db,
                    item_id=t.item_id,
                    bin_id=t.bin_id,
                    warehouse_id=so.warehouse_id,
                    quantity=qty_picked,
                    lot_number=None,
                )
            db.execute(
                text(
                    "UPDATE sales_order_lines "
                    "   SET quantity_picked = GREATEST(quantity_picked - :picked_qty, 0), "
                    "       quantity_allocated = GREATEST(quantity_allocated - :alloc_qty, 0) "
                    " WHERE so_line_id = :sol_id"
                ),
                {"picked_qty": qty_picked, "alloc_qty": qty_allocated, "sol_id": t.so_line_id},
            )
            db.execute(
                text(
                    "UPDATE pick_tasks SET status = :released "
                    " WHERE pick_task_id = :ptid"
                ),
                {"released": TASK_RELEASED, "ptid": t.pick_task_id},
            )
            if qty_picked > 0:
                released_details.append({
                    "pick_task_id": t.pick_task_id,
                    "so_line_id": t.so_line_id,
                    "item_id": t.item_id,
                    "bin_id": t.bin_id,
                    "quantity": qty_picked,
                })

    if target_below_picked:
        remaining = db.execute(
            text(
                "SELECT COALESCE(SUM(quantity_picked), 0) AS total "
                "  FROM sales_order_lines WHERE so_id = :sid"
            ),
            {"sid": so_id},
        ).scalar()
        if remaining and int(remaining) > 0:
            raise RevertNotAllowed(
                "cannot demote below PICKED while quantity_picked remains; "
                "release the remaining pick_tasks or pick a higher target status",
                kind="picked_qty_remaining",
                remaining_picked=int(remaining),
                target_status=new_status,
            )

    if need_unpack:
        db.execute(
            text(
                "UPDATE sales_order_lines SET quantity_packed = 0 "
                " WHERE so_id = :sid AND quantity_packed > 0"
            ),
            {"sid": so_id},
        )
        db.execute(
            text("UPDATE sales_orders SET packed_at = NULL WHERE so_id = :sid"),
            {"sid": so_id},
        )
        write_audit_log(
            db,
            action_type=ACTION_SO_UNPACKED,
            entity_type="SO",
            entity_id=so_id,
            user_id=username,
            warehouse_id=so.warehouse_id,
            details={"from_status": so.status, "to_status": new_status},
        )

    if need_unship:
        db.execute(
            text(
                "UPDATE sales_orders "
                "   SET tracking_number = NULL, carrier = NULL, shipped_at = NULL "
                " WHERE so_id = :sid"
            ),
            {"sid": so_id},
        )
        write_audit_log(
            db,
            action_type=ACTION_SO_UNSHIPPED,
            entity_type="SO",
            entity_id=so_id,
            user_id=username,
            warehouse_id=so.warehouse_id,
            details={
                "prev_tracking_number": so.tracking_number,
                "prev_carrier": so.carrier,
                "prev_shipped_at": so.shipped_at.isoformat() if so.shipped_at else None,
            },
        )

    for d in released_details:
        write_audit_log(
            db,
            action_type=ACTION_SO_PICK_RELEASED,
            entity_type="SO",
            entity_id=so_id,
            user_id=username,
            warehouse_id=so.warehouse_id,
            details=d,
        )

    status_changed = new_status != so.status
    if status_changed:
        db.execute(
            text("UPDATE sales_orders SET status = :status WHERE so_id = :sid"),
            {"status": new_status, "sid": so_id},
        )
        write_audit_log(
            db,
            action_type=ACTION_SO_STATUS_REVERTED,
            entity_type="SO",
            entity_id=so_id,
            user_id=username,
            warehouse_id=so.warehouse_id,
            details={
                "from_status": so.status,
                "to_status": new_status,
                "released_pick_tasks": [d["pick_task_id"] for d in released_details],
                "unpacked": bool(need_unpack),
                "unshipped": bool(need_unship),
            },
        )

    return {
        "so_id": so_id,
        "so_number": so.so_number,
        "from_status": so.status,
        "to_status": new_status,
        "released_pick_tasks": released_details,
        "unpacked": bool(need_unpack),
        "unshipped": bool(need_unship),
    }


class AdminPickError(Exception):

    def __init__(self, message: str, kind: str, **context):
        super().__init__(message)
        self.kind = kind
        self.context = context


def record_admin_pick(db, *, so_id: int, picks, username: str) -> dict:
    so = db.execute(
        text(
            "SELECT so_id, so_number, external_id, status, warehouse_id, "
            "       order_type "
            "  FROM sales_orders WHERE so_id = :sid FOR UPDATE"
        ),
        {"sid": so_id},
    ).fetchone()
    if so is None:
        raise AdminPickError(
            f"sales order {so_id} not found",
            kind="so_not_found",
        )
    if not order_type_allows_fulfillment_ops(so.order_type):
        raise AdminPickError(
            "cannot admin-pick a return SO",
            kind="not_eligible",
            order_type=so.order_type,
        )
    if so.status != SO_OPEN:
        raise AdminPickError(
            f"sales order must be OPEN to admin-pick (current: {so.status})",
            kind="so_not_open",
            current_status=so.status,
        )

    pick_entries = list(picks)
    if not pick_entries:
        raise AdminPickError("no picks supplied", kind="empty")

    by_line: dict[int, int] = {}
    for p in pick_entries:
        by_line[p["so_line_id"]] = by_line.get(p["so_line_id"], 0) + p["quantity"]

    line_rows = db.execute(
        text(
            "SELECT so_line_id, item_id, quantity_ordered, quantity_picked, "
            "       quantity_allocated "
            "  FROM sales_order_lines "
            " WHERE so_line_id = ANY(:ids) AND so_id = :sid "
            " FOR UPDATE"
        ),
        {"ids": list(by_line.keys()), "sid": so_id},
    ).fetchall()
    line_by_id = {ln.so_line_id: ln for ln in line_rows}
    missing = [lid for lid in by_line if lid not in line_by_id]
    if missing:
        raise AdminPickError(
            f"so_line_id(s) not on SO {so_id}: {missing}",
            kind="line_not_on_so",
            missing_line_ids=missing,
        )
    for lid, total in by_line.items():
        ln = line_by_id[lid]
        remaining = ln.quantity_ordered - ln.quantity_picked
        if total > remaining:
            raise AdminPickError(
                f"line {lid} over-pick: requested {total}, remaining {remaining}",
                kind="over_pick",
                so_line_id=lid,
                requested=total,
                remaining=remaining,
            )

    bin_ids = sorted({p["bin_id"] for p in pick_entries})
    bin_rows = db.execute(
        text("SELECT bin_id, warehouse_id FROM bins WHERE bin_id = ANY(:ids)"),
        {"ids": bin_ids},
    ).fetchall()
    bin_warehouse = {b.bin_id: b.warehouse_id for b in bin_rows}
    for bid in bin_ids:
        if bid not in bin_warehouse:
            raise AdminPickError(
                f"bin {bid} not found", kind="bin_not_found", bin_id=bid,
            )
        if bin_warehouse[bid] != so.warehouse_id:
            raise AdminPickError(
                f"bin {bid} is in warehouse {bin_warehouse[bid]}, "
                f"SO {so_id} is in warehouse {so.warehouse_id}",
                kind="bin_wrong_warehouse",
                bin_id=bid,
                bin_warehouse=bin_warehouse[bid],
                so_warehouse=so.warehouse_id,
            )

    batch_number = (
        f"ADMIN-PICK-{so_id}-"
        f"{datetime.now(timezone.utc).strftime('%Y%m%d%H%M%S%f')}"
    )
    batch_id = db.execute(
        text(
            "INSERT INTO pick_batches "
            "  (batch_number, warehouse_id, assigned_to, status, "
            "   started_at, completed_at) "
            "VALUES (:bn, :wh, :user, :st, NOW(), NOW()) "
            "RETURNING batch_id"
        ),
        {
            "bn": batch_number,
            "wh": so.warehouse_id,
            "user": username,
            "st": BATCH_COMPLETED,
        },
    ).scalar()
    db.execute(
        text(
            "INSERT INTO pick_batch_orders (batch_id, so_id) "
            "VALUES (:bid, :sid)"
        ),
        {"bid": batch_id, "sid": so_id},
    )

    created_task_ids: list[int] = []
    for seq, pick in enumerate(pick_entries, start=1):
        line = line_by_id[pick["so_line_id"]]

        updated = db.execute(
            text(
                "UPDATE inventory "
                "   SET quantity_on_hand = quantity_on_hand - :qty, "
                "       updated_at = NOW() "
                " WHERE item_id = :iid AND bin_id = :bid "
                "   AND quantity_on_hand - quantity_allocated >= :qty "
                "RETURNING inventory_id"
            ),
            {
                "qty": pick["quantity"],
                "iid": line.item_id,
                "bid": pick["bin_id"],
            },
        ).fetchone()
        if updated is None:
            raise AdminPickError(
                f"bin {pick['bin_id']} has insufficient available stock "
                f"for line {pick['so_line_id']} (requested {pick['quantity']})",
                kind="insufficient_available",
                so_line_id=pick["so_line_id"],
                bin_id=pick["bin_id"],
                requested=pick["quantity"],
            )

        db.execute(
            text(
                "UPDATE sales_order_lines "
                "   SET quantity_picked = quantity_picked + :qty, "
                "       quantity_allocated = GREATEST( "
                "           quantity_allocated, quantity_picked + :qty "
                "       ) "
                " WHERE so_line_id = :sol_id"
            ),
            {"qty": pick["quantity"], "sol_id": pick["so_line_id"]},
        )

        task_id = db.execute(
            text(
                "INSERT INTO pick_tasks "
                "  (batch_id, so_id, so_line_id, item_id, bin_id, "
                "   quantity_to_pick, quantity_picked, pick_sequence, "
                "   status, picked_by, picked_at, scan_confirmed) "
                "VALUES (:bid, :sid, :sol, :iid, :bin, "
                "        :qty, :qty, :seq, "
                "        :st, :user, NOW(), TRUE) "
                "RETURNING pick_task_id"
            ),
            {
                "bid": batch_id,
                "sid": so_id,
                "sol": pick["so_line_id"],
                "iid": line.item_id,
                "bin": pick["bin_id"],
                "qty": pick["quantity"],
                "seq": seq,
                "st": TASK_PICKED,
                "user": username,
            },
        ).scalar()
        created_task_ids.append(task_id)

        item_sku = db.execute(
            text("SELECT sku FROM items WHERE item_id = :iid"),
            {"iid": line.item_id},
        ).scalar()
        write_audit_log(
            db,
            action_type=ACTION_PICK,
            entity_type="SO",
            entity_id=so_id,
            user_id=username,
            warehouse_id=so.warehouse_id,
            details={
                "source": "admin_virtual",
                "sku": item_sku,
                "quantity_to_pick": pick["quantity"],
                "quantity_picked": pick["quantity"],
                "pick_task_id": task_id,
                "item_id": line.item_id,
                "bin_id": pick["bin_id"],
                "batch_id": batch_id,
                "so_line_id": pick["so_line_id"],
            },
        )

    return {
        "batch_id": batch_id,
        "batch_number": batch_number,
        "pick_task_ids": created_task_ids,
        "picks_applied": len(created_task_ids),
    }


def maybe_promote_so_to_picked(db, *, so_id: int, username: str) -> bool:
    short = db.execute(
        text(
            "SELECT 1 FROM sales_order_lines "
            " WHERE so_id = :sid AND quantity_picked < quantity_ordered "
            " LIMIT 1"
        ),
        {"sid": so_id},
    ).fetchone()
    if short is not None:
        return False

    so = db.execute(
        text(
            "SELECT so_id, so_number, external_id, status, warehouse_id "
            "  FROM sales_orders WHERE so_id = :sid FOR UPDATE"
        ),
        {"sid": so_id},
    ).fetchone()
    if so is None:
        return False
    if so.status != SO_OPEN:
        return False

    db.execute(
        text(
            "UPDATE sales_orders SET status = :st, picked_at = NOW() "
            " WHERE so_id = :sid"
        ),
        {"sid": so_id, "st": SO_PICKED},
    )

    if not has_request_context():
        return True

    line_rows = db.execute(
        text(
            """
            SELECT i.external_id AS item_external_id, sol.quantity_picked
              FROM sales_order_lines sol
              JOIN items i ON i.item_id = sol.item_id
             WHERE sol.so_id = :sid
             ORDER BY sol.line_number
            """
        ),
        {"sid": so_id},
    ).fetchall()
    completed_at = (
        datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
    )
    emit_event(
        db,
        event_type="pick.confirmed",
        event_version=1,
        aggregate_type="sales_order",
        aggregate_id=so.so_id,
        aggregate_external_id=so.external_id,
        warehouse_id=so.warehouse_id,
        source_txn_id=g.source_txn_id,
        payload={
            "sales_order_external_id": str(so.external_id),
            "lines": [
                {
                    "item_external_id": str(line.item_external_id),
                    "quantity_picked": line.quantity_picked,
                    "lot_number": None,
                    "serial_number": None,
                }
                for line in line_rows
            ],
            "completed_by_user_external_id": get_user_external_id(db, username),
            "completed_at": completed_at,
        },
    )
    return True
