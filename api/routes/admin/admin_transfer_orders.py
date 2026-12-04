import json
import math
import uuid
from typing import List, Optional

from flask import g, jsonify, request
from psycopg2.errors import UniqueViolation
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from datetime import datetime, timezone

from constants import (
    ACTION_TO_APPROVED,
    ACTION_TO_CANCELLED,
    ACTION_TO_CLOSED,
    ACTION_TO_CREATED,
    ACTION_TO_DELETED,
    ACTION_TO_LINE_SHORT_CLOSED,
    ACTION_TO_REJECTED,
    ACTION_TO_SUBMITTED,
)
from middleware.auth_middleware import (
    check_warehouse_access,
    require_admin_or_page_permission,
    require_auth,
)
from middleware.db import with_db
from routes.admin import admin_bp
from schemas.csv_import import TransferOrderImportRow
from services.audit_service import write_audit_log
from services.events_service import emit_event, resolve_source_external_id
from services.transfer_order_service import (
    TO_APPROVAL_APPROVED,
    TO_APPROVAL_PENDING,
    TO_APPROVAL_REJECTED,
    TO_LINE_PENDING,
    TO_LINE_PARTIALLY_PICKED,
    TO_LINE_PICKED,
    TO_LINE_SHORT_CLOSED,
    TO_STATUS_AWAITING_APPROVAL,
    TO_STATUS_CANCELLED,
    TO_STATUS_CLOSED,
    TO_STATUS_OPEN,
    TO_STATUS_PARTIALLY_PICKED,
    evaluate_to_closure,
    generate_to_number,
    submit_picks,
    validate_header_transition,
    validate_line_transition,
)


class _ImportRequest(BaseModel):

    model_config = ConfigDict(extra="forbid")

    source_warehouse_code: str = Field(..., min_length=1, max_length=20)
    destination_warehouse_code: str = Field(..., min_length=1, max_length=20)
    notes: Optional[str] = Field(None, max_length=2000)
    records: List[dict] = Field(..., min_length=1, max_length=5000)

    @field_validator("source_warehouse_code", "destination_warehouse_code")
    @classmethod
    def _strip(cls, v):
        return v.strip()


def _serialise_to_header(row) -> dict:
    return {
        "to_id": row.to_id,
        "to_number": row.to_number,
        "source_warehouse_id": row.source_warehouse_id,
        "destination_warehouse_id": row.destination_warehouse_id,
        "status": row.status,
        "created_by": row.created_by,
        "notes": row.notes,
        "external_id": str(row.external_id),
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
    }


def _serialise_to_line(row) -> dict:
    return {
        "to_line_id": row.to_line_id,
        "to_id": row.to_id,
        "item_id": row.item_id,
        "sku": getattr(row, "sku", None),
        "item_name": getattr(row, "item_name", None),
        "line_number": row.line_number,
        "requested_qty": row.requested_qty,
        "committed_qty": row.committed_qty,
        "picked_qty": row.picked_qty,
        "approved_qty": row.approved_qty,
        "status": row.status,
    }


def _serialise_to_approval(row) -> dict:
    return {
        "to_approval_id": row.to_approval_id,
        "to_id": row.to_id,
        "submitted_by": row.submitted_by,
        "submitted_at": row.submitted_at.isoformat() if row.submitted_at else None,
        "approved_by": row.approved_by,
        "approved_at": row.approved_at.isoformat() if row.approved_at else None,
        "rejected_at": row.rejected_at.isoformat() if row.rejected_at else None,
        "rejection_reason": row.rejection_reason,
        "status": row.status,
        "external_id": str(row.external_id),
    }


@admin_bp.route("/transfer-orders", methods=["GET"])
@require_auth
@require_admin_or_page_permission("transfer-orders")
@with_db
def list_transfer_orders():
    page = request.args.get("page", 1, type=int)
    per_page = min(request.args.get("per_page", 50, type=int), 1000)

    status_filter = request.args.get("status")
    source_warehouse = request.args.get("source_warehouse_id", type=int)
    destination_warehouse = request.args.get("destination_warehouse_id", type=int)

    where_clauses, params = [], {}
    if status_filter:
        where_clauses.append("status = :status")
        params["status"] = status_filter
    if source_warehouse:
        where_clauses.append("source_warehouse_id = :swid")
        params["swid"] = source_warehouse
    if destination_warehouse:
        where_clauses.append("destination_warehouse_id = :dwid")
        params["dwid"] = destination_warehouse

    where_sql = ("WHERE " + " AND ".join(where_clauses)) if where_clauses else ""

    total = g.db.execute(
        text(f"SELECT COUNT(*) FROM transfer_orders {where_sql}"),
        params,
    ).scalar()
    pages = max(1, math.ceil(total / per_page)) if total else 1

    params["limit"] = per_page
    params["offset"] = (page - 1) * per_page
    rows = g.db.execute(
        text(
            f"""
            SELECT to_id, to_number, source_warehouse_id, destination_warehouse_id,
                   status, created_by, notes, external_id, created_at, updated_at
              FROM transfer_orders {where_sql}
             ORDER BY to_id DESC
             LIMIT :limit OFFSET :offset
            """
        ),
        params,
    ).fetchall()

    return jsonify({
        "transfer_orders": [_serialise_to_header(r) for r in rows],
        "total": total,
        "page": page,
        "per_page": per_page,
        "pages": pages,
    })


@admin_bp.route("/transfer-orders/<int:to_id>", methods=["GET"])
@require_auth
@require_admin_or_page_permission("transfer-orders")
@with_db
def get_transfer_order(to_id):
    header = g.db.execute(
        text(
            """
            SELECT to_id, to_number, source_warehouse_id, destination_warehouse_id,
                   status, created_by, notes, external_id, created_at, updated_at
              FROM transfer_orders WHERE to_id = :tid
            """
        ),
        {"tid": to_id},
    ).fetchone()
    if not header:
        return jsonify({"error": "Ordem de transferência não encontrada"}), 404

    lines = g.db.execute(
        text(
            """
            SELECT tol.to_line_id, tol.to_id, tol.item_id,
                   i.sku, i.item_name,
                   tol.line_number, tol.requested_qty, tol.committed_qty,
                   tol.picked_qty, tol.approved_qty, tol.status
              FROM transfer_order_lines tol
              JOIN items i ON i.item_id = tol.item_id
             WHERE tol.to_id = :tid
             ORDER BY tol.line_number
            """
        ),
        {"tid": to_id},
    ).fetchall()

    approvals = g.db.execute(
        text(
            """
            SELECT to_approval_id, to_id, submitted_by, submitted_at,
                   approved_by, approved_at, rejected_at, rejection_reason,
                   status, external_id
              FROM transfer_order_approvals
             WHERE to_id = :tid
             ORDER BY submitted_at DESC
            """
        ),
        {"tid": to_id},
    ).fetchall()

    return jsonify({
        "transfer_order": _serialise_to_header(header),
        "lines": [_serialise_to_line(r) for r in lines],
        "approvals": [_serialise_to_approval(r) for r in approvals],
    })


def _release_reservations(db, to_id: int, source_warehouse_id: int) -> None:
    lines = db.execute(
        text(
            """
            SELECT to_line_id, item_id, committed_qty - approved_qty AS to_release
              FROM transfer_order_lines
             WHERE to_id = :tid AND committed_qty > approved_qty
             ORDER BY item_id ASC
            """
        ),
        {"tid": to_id},
    ).fetchall()
    for row in lines:
        if row.to_release <= 0:
            continue
        _release_inventory_allocation(
            db, row.item_id, source_warehouse_id, row.to_release,
        )


def _release_inventory_allocation(
    db, item_id: int, warehouse_id: int, delta: int,
) -> None:
    if delta <= 0:
        return
    inv_rows = db.execute(
        text(
            """
            SELECT inv.inventory_id, inv.quantity_allocated
              FROM inventory inv
             WHERE inv.item_id = :iid AND inv.warehouse_id = :wid
               AND inv.quantity_allocated > 0
             ORDER BY inv.inventory_id ASC
             FOR UPDATE OF inv
            """
        ),
        {"iid": item_id, "wid": warehouse_id},
    ).fetchall()
    remaining = delta
    for ir in inv_rows:
        if remaining <= 0:
            break
        give = min(remaining, ir.quantity_allocated)
        if give == 0:
            continue
        db.execute(
            text(
                "UPDATE inventory "
                "   SET quantity_allocated = quantity_allocated - :delta "
                " WHERE inventory_id = :inv_id"
            ),
            {"delta": give, "inv_id": ir.inventory_id},
        )
        remaining -= give


@admin_bp.route("/transfer-orders/<int:to_id>/cancel", methods=["POST"])
@require_auth
@require_admin_or_page_permission("transfer-orders")
@with_db
def cancel_transfer_order(to_id):
    header = g.db.execute(
        text(
            "SELECT to_id, to_number, status, source_warehouse_id "
            "  FROM transfer_orders WHERE to_id = :tid FOR UPDATE"
        ),
        {"tid": to_id},
    ).fetchone()
    if not header:
        return jsonify({"error": "Ordem de transferência não encontrada"}), 404

    try:
        validate_header_transition(header.status, TO_STATUS_CANCELLED)
    except ValueError as exc:
        return jsonify({
            "error": "invalid_status_for_cancel",
            "current_status": header.status,
            "detail": str(exc),
        }), 409

    non_pending_approvals = g.db.execute(
        text(
            "SELECT COUNT(*) FROM transfer_order_approvals "
            " WHERE to_id = :tid AND status <> 'PENDING'"
        ),
        {"tid": to_id},
    ).scalar()
    if non_pending_approvals > 0:
        return jsonify({
            "error": "to_already_partially_approved",
            "non_pending_approvals": non_pending_approvals,
        }), 409

    _release_reservations(g.db, to_id, header.source_warehouse_id)

    g.db.execute(
        text(
            "UPDATE transfer_orders SET status = :st, updated_at = NOW() "
            " WHERE to_id = :tid"
        ),
        {"st": TO_STATUS_CANCELLED, "tid": to_id},
    )

    write_audit_log(
        g.db,
        action_type=ACTION_TO_CANCELLED,
        entity_type="TO",
        entity_id=to_id,
        user_id=g.current_user["username"],
        warehouse_id=header.source_warehouse_id,
        details={
            "to_number": header.to_number,
            "previous_status": header.status,
        },
    )
    g.db.commit()
    return jsonify({"to_id": to_id, "status": TO_STATUS_CANCELLED})


@admin_bp.route("/transfer-orders/<int:to_id>", methods=["DELETE"])
@require_auth
@require_admin_or_page_permission("transfer-orders")
@with_db
def delete_transfer_order(to_id):
    header = g.db.execute(
        text(
            "SELECT to_id, to_number, status, source_warehouse_id "
            "  FROM transfer_orders WHERE to_id = :tid FOR UPDATE"
        ),
        {"tid": to_id},
    ).fetchone()
    if not header:
        return jsonify({"error": "Ordem de transferência não encontrada"}), 404

    any_picks = g.db.execute(
        text(
            "SELECT COUNT(*) FROM transfer_order_lines "
            " WHERE to_id = :tid AND picked_qty > 0"
        ),
        {"tid": to_id},
    ).scalar()
    any_approvals = g.db.execute(
        text(
            "SELECT COUNT(*) FROM transfer_order_approvals "
            " WHERE to_id = :tid"
        ),
        {"tid": to_id},
    ).scalar()
    if any_picks > 0 or any_approvals > 0:
        return jsonify({
            "error": "to_not_deletable",
            "any_picks": any_picks,
            "any_approvals": any_approvals,
            "detail": (
                "Use cancelar para OTs com separações ou aprovações; excluir só se aplica a OTs ABERTAS sem atividade posterior."
            ),
        }), 409

    _release_reservations(g.db, to_id, header.source_warehouse_id)

    write_audit_log(
        g.db,
        action_type=ACTION_TO_DELETED,
        entity_type="TO",
        entity_id=to_id,
        user_id=g.current_user["username"],
        warehouse_id=header.source_warehouse_id,
        details={
            "to_number": header.to_number,
            "previous_status": header.status,
        },
    )
    g.db.execute(
        text("DELETE FROM transfer_orders WHERE to_id = :tid"),
        {"tid": to_id},
    )
    g.db.commit()
    return ("", 204)


@admin_bp.route(
    "/transfer-orders/<int:to_id>/lines/<int:line_id>/short-close",
    methods=["POST"],
)
@require_auth
@require_admin_or_page_permission("transfer-orders")
@with_db
def short_close_to_line(to_id, line_id):
    line = g.db.execute(
        text(
            """
            SELECT tol.to_line_id, tol.to_id, tol.item_id, tol.line_number,
                   tol.requested_qty, tol.committed_qty, tol.picked_qty,
                   tol.approved_qty, tol.status,
                   o.source_warehouse_id, o.to_number
              FROM transfer_order_lines tol
              JOIN transfer_orders o ON o.to_id = tol.to_id
             WHERE tol.to_line_id = :lid AND tol.to_id = :tid
             FOR UPDATE OF tol
            """
        ),
        {"lid": line_id, "tid": to_id},
    ).fetchone()
    if not line:
        return jsonify({"error": "Linha da ordem de transferência não encontrada"}), 404

    try:
        validate_line_transition(line.status, TO_LINE_SHORT_CLOSED)
    except ValueError as exc:
        return jsonify({
            "error": "invalid_line_status_for_short_close",
            "current_status": line.status,
            "detail": str(exc),
        }), 409

    remaining = line.committed_qty - line.approved_qty
    if remaining > 0:
        _release_inventory_allocation(
            g.db, line.item_id, line.source_warehouse_id, remaining,
        )

    g.db.execute(
        text(
            "UPDATE transfer_order_lines "
            "   SET status = :st "
            " WHERE to_line_id = :lid"
        ),
        {"st": TO_LINE_SHORT_CLOSED, "lid": line_id},
    )

    write_audit_log(
        g.db,
        action_type=ACTION_TO_LINE_SHORT_CLOSED,
        entity_type="TO_LINE",
        entity_id=line_id,
        user_id=g.current_user["username"],
        warehouse_id=line.source_warehouse_id,
        details={
            "to_id": to_id,
            "to_number": line.to_number,
            "line_number": line.line_number,
            "previous_status": line.status,
            "released_qty": remaining,
        },
    )
    g.db.commit()
    return jsonify({
        "to_line_id": line_id,
        "status": TO_LINE_SHORT_CLOSED,
        "released_qty": remaining,
    })


def _resolve_warehouse_id(db, code: str) -> Optional[int]:
    row = db.execute(
        text(
            "SELECT warehouse_id FROM warehouses "
            " WHERE warehouse_code = :code AND is_active = TRUE"
        ),
        {"code": code},
    ).fetchone()
    return row.warehouse_id if row else None


@admin_bp.route("/transfer-orders/import", methods=["POST"])
@require_auth
@require_admin_or_page_permission("transfer-orders")
@with_db
def import_transfer_order():

    try:
        body = _ImportRequest.model_validate(request.get_json() or {})
    except ValidationError as exc:
        return jsonify({
            "error": "validation_error",
            "details": exc.errors(include_url=False, include_context=False),
        }), 422

    if body.source_warehouse_code == body.destination_warehouse_code:
        return jsonify({
            "error": "source_and_destination_must_differ",
            "warehouse_code": body.source_warehouse_code,
        }), 422

    src_id = _resolve_warehouse_id(g.db, body.source_warehouse_code)
    if src_id is None:
        return jsonify({
            "error": "unknown_warehouse",
            "field": "source_warehouse_code",
            "value": body.source_warehouse_code,
        }), 404
    dst_id = _resolve_warehouse_id(g.db, body.destination_warehouse_code)
    if dst_id is None:
        return jsonify({
            "error": "unknown_warehouse",
            "field": "destination_warehouse_code",
            "value": body.destination_warehouse_code,
        }), 404

    errors = []
    rows = []
    for idx, raw in enumerate(body.records):
        try:
            row = TransferOrderImportRow.model_validate(raw)
        except ValidationError as exc:
            errors.append({
                "row_index": idx,
                "error_kind": "validation_error",
                "details": exc.errors(
                    include_url=False, include_context=False,
                ),
            })
            continue
        item_row = g.db.execute(
            text("SELECT item_id FROM items WHERE sku = :sku"),
            {"sku": row.sku},
        ).fetchone()
        if item_row is None:
            errors.append({
                "row_index": idx,
                "error_kind": "unknown_sku",
                "sku": row.sku,
            })
            continue
        rows.append({
            "row_index": idx,
            "sku": row.sku,
            "item_id": item_row.item_id,
            "requested_qty": row.quantity,
        })
    if errors:
        return jsonify({
            "error": "row_errors",
            "rows": errors,
        }), 422

    rows.sort(key=lambda r: r["item_id"])

    shortages = []
    line_inserts = []
    for line_number, row in enumerate(rows, start=1):
        inv_rows = g.db.execute(
            text(
                """
                SELECT inv.inventory_id, inv.quantity_on_hand,
                       inv.quantity_allocated
                  FROM inventory inv
                 WHERE inv.item_id = :iid AND inv.warehouse_id = :wid
                 ORDER BY inv.inventory_id ASC
                 FOR UPDATE OF inv
                """
            ),
            {"iid": row["item_id"], "wid": src_id},
        ).fetchall()
        total_available = sum(
            max(0, ir.quantity_on_hand - ir.quantity_allocated)
            for ir in inv_rows
        )
        committed = max(0, min(row["requested_qty"], total_available))
        remaining = committed
        for ir in inv_rows:
            if remaining <= 0:
                break
            avail = max(0, ir.quantity_on_hand - ir.quantity_allocated)
            take = min(remaining, avail)
            if take == 0:
                continue
            g.db.execute(
                text(
                    "UPDATE inventory "
                    "   SET quantity_allocated = quantity_allocated + :delta "
                    " WHERE inventory_id = :inv_id"
                ),
                {"delta": take, "inv_id": ir.inventory_id},
            )
            remaining -= take
        if committed < row["requested_qty"]:
            shortages.append({
                "row_index": row["row_index"],
                "sku": row["sku"],
                "requested_qty": row["requested_qty"],
                "available_qty": total_available,
                "committed_qty": committed,
                "shortfall": row["requested_qty"] - committed,
            })
        line_inserts.append((
            row["item_id"], line_number, row["requested_qty"], committed,
        ))

    to_id = None
    for attempt in range(2):
        to_number = generate_to_number()
        try:
            result = g.db.execute(
                text(
                    """
                    INSERT INTO transfer_orders
                        (to_number, source_warehouse_id, destination_warehouse_id,
                         created_by, notes, external_id)
                    VALUES (:tn, :src, :dst, :cby, :notes, :ext)
                    RETURNING to_id, to_number
                    """
                ),
                {
                    "tn": to_number,
                    "src": src_id,
                    "dst": dst_id,
                    "cby": g.current_user["username"],
                    "notes": body.notes,
                    "ext": str(uuid.uuid4()),
                },
            )
            row = result.fetchone()
            to_id = row.to_id
            to_number = row.to_number
            break
        except IntegrityError as exc:
            g.db.rollback()
            if isinstance(exc.orig, UniqueViolation) and attempt == 0:
                continue
            raise
    if to_id is None:
        return jsonify({"error": "to_number_collision"}), 500

    for item_id, line_number, requested, committed in line_inserts:
        line_status = TO_LINE_PENDING if committed > 0 else TO_LINE_SHORT_CLOSED
        g.db.execute(
            text(
                """
                INSERT INTO transfer_order_lines
                    (to_id, item_id, line_number, requested_qty,
                     committed_qty, status)
                VALUES (:tid, :iid, :ln, :req, :com, :st)
                """
            ),
            {
                "tid": to_id, "iid": item_id, "ln": line_number,
                "req": requested, "com": committed, "st": line_status,
            },
        )

    write_audit_log(
        g.db,
        action_type=ACTION_TO_CREATED,
        entity_type="TO",
        entity_id=to_id,
        user_id=g.current_user["username"],
        warehouse_id=src_id,
        details={
            "to_number": to_number,
            "source_warehouse_id": src_id,
            "destination_warehouse_id": dst_id,
            "line_count": len(line_inserts),
            "shortage_count": len(shortages),
        },
    )
    g.db.commit()

    return jsonify({
        "to_id": to_id,
        "to_number": to_number,
        "source_warehouse_id": src_id,
        "destination_warehouse_id": dst_id,
        "line_count": len(line_inserts),
        "shortages": shortages,
    }), 201


@admin_bp.route(
    "/transfer-orders/<int:to_id>/start-picking", methods=["POST"],
)
@require_auth
@require_admin_or_page_permission("transfer-orders")
@with_db
def start_to_picking(to_id):
    header = g.db.execute(
        text(
            "SELECT to_id, to_number, status, source_warehouse_id "
            "  FROM transfer_orders WHERE to_id = :tid FOR UPDATE"
        ),
        {"tid": to_id},
    ).fetchone()
    if not header:
        return jsonify({"error": "Ordem de transferência não encontrada"}), 404
    if header.status not in (TO_STATUS_OPEN, TO_STATUS_PARTIALLY_PICKED):
        return jsonify({
            "error": "invalid_status_for_start_picking",
            "current_status": header.status,
        }), 409

    lines = g.db.execute(
        text(
            """
            SELECT to_line_id, item_id, line_number,
                   committed_qty, picked_qty
              FROM transfer_order_lines
             WHERE to_id = :tid
               AND status IN ('PENDING', 'PARTIALLY_PICKED')
               AND committed_qty > picked_qty
             ORDER BY line_number
            """
        ),
        {"tid": to_id},
    ).fetchall()
    if not lines:
        return jsonify({
            "error": "no_lines_to_pick",
            "detail": "Todas as linhas estão totalmente separadas ou fechadas por falta.",
        }), 409

    from datetime import datetime
    batch_number = (
        f"BATCH-TO-{header.to_number[3:]}-"
        f"{datetime.now().strftime('%H%M%S%f')[:9]}"
    )
    batch_row = g.db.execute(
        text(
            "INSERT INTO pick_batches "
            "(batch_number, warehouse_id, status, assigned_to) "
            "VALUES (:bn, :wid, 'OPEN', :user) RETURNING batch_id"
        ),
        {
            "bn": batch_number,
            "wid": header.source_warehouse_id,
            "user": g.current_user["username"],
        },
    ).fetchone()
    batch_id = batch_row.batch_id

    pick_sequence = 0
    tasks_created = 0
    for line in lines:
        remaining = line.committed_qty - line.picked_qty
        inv_rows = g.db.execute(
            text(
                """
                SELECT inv.inventory_id, inv.bin_id, inv.quantity_on_hand,
                       inv.quantity_allocated
                  FROM inventory inv
                 WHERE inv.item_id = :iid AND inv.warehouse_id = :wid
                   AND inv.quantity_on_hand > 0
                 ORDER BY inv.inventory_id ASC
                """
            ),
            {"iid": line.item_id, "wid": header.source_warehouse_id},
        ).fetchall()
        for ir in inv_rows:
            if remaining <= 0:
                break
            take = min(remaining, ir.quantity_on_hand)
            if take == 0:
                continue
            pick_sequence += 1
            g.db.execute(
                text(
                    """
                    INSERT INTO pick_tasks
                        (batch_id, to_id, to_line_id, item_id, bin_id,
                         quantity_to_pick, pick_sequence, status)
                    VALUES (:bid, :tid, :lid, :iid, :binid, :qty,
                            :seq, 'PENDING')
                    """
                ),
                {
                    "bid": batch_id,
                    "tid": to_id,
                    "lid": line.to_line_id,
                    "iid": line.item_id,
                    "binid": ir.bin_id,
                    "qty": take,
                    "seq": pick_sequence,
                },
            )
            remaining -= take
            tasks_created += 1
        if remaining > 0:
            g.db.rollback()
            return jsonify({
                "error": "no_pickable_inventory",
                "to_line_id": line.to_line_id,
                "item_id": line.item_id,
                "remaining": remaining,
            }), 409

    g.db.commit()
    return jsonify({
        "batch_id": batch_id,
        "batch_number": batch_number,
        "tasks_created": tasks_created,
    }), 201


@admin_bp.route("/picker/transfer-orders/<int:to_id>", methods=["GET"])
@require_auth
@with_db
def picker_get_transfer_order(to_id):
    header = g.db.execute(
        text(
            """
            SELECT to_id, to_number, source_warehouse_id,
                   destination_warehouse_id, status,
                   created_by, notes, external_id, created_at, updated_at
              FROM transfer_orders WHERE to_id = :tid
            """
        ),
        {"tid": to_id},
    ).fetchone()
    if not header or not check_warehouse_access(header.source_warehouse_id)[0]:
        return jsonify({"error": "Ordem de transferência não encontrada"}), 404

    lines = g.db.execute(
        text(
            """
            SELECT tol.to_line_id, tol.to_id, tol.item_id,
                   i.sku, i.item_name,
                   tol.line_number, tol.requested_qty, tol.committed_qty,
                   tol.picked_qty, tol.approved_qty, tol.status
              FROM transfer_order_lines tol
              JOIN items i ON i.item_id = tol.item_id
             WHERE tol.to_id = :tid
             ORDER BY tol.line_number
            """
        ),
        {"tid": to_id},
    ).fetchall()

    return jsonify({
        "transfer_order": _serialise_to_header(header),
        "lines": [_serialise_to_line(r) for r in lines],
    })


@admin_bp.route("/picker/transfer-orders/<int:to_id>/submit", methods=["POST"])
@require_auth
@with_db
def submit_transfer_order_picks(to_id):
    source = g.db.execute(
        text("SELECT source_warehouse_id FROM transfer_orders WHERE to_id = :tid"), {"tid": to_id}
    ).fetchone()
    if source is not None and not check_warehouse_access(source.source_warehouse_id)[0]:
        return jsonify({"error": "Ordem de transferência não encontrada"}), 404
    result = submit_picks(g.db, to_id, g.current_user["username"])
    if not result["ok"]:
        reason = result["reason"]
        if reason == "not_found":
            return jsonify({"error": "Ordem de transferência não encontrada"}), 404
        if reason == "invalid_status":
            return jsonify({
                "error": "invalid_status_for_submit",
                "current_status": result["current_status"],
            }), 409
        return jsonify({
            "error": "nothing_picked",
            "detail": (
                "Nenhuma separação nova desde o último envio. Separe mais linhas antes de enviar."
            ),
        }), 422
    g.db.commit()
    return jsonify({
        "to_approval_id": result["to_approval_id"],
        "status": "PENDING",
        "to_status": result["to_status"],
        "line_count": result["line_count"],
    }), 201


def _self_approval_blocked(db) -> bool:
    row = db.execute(
        text(
            "SELECT value FROM app_settings "
            " WHERE key = 'transfer_order_block_self_approval'"
        ),
    ).fetchone()
    return bool(row and str(row.value).lower() == "true")


def _decrement_source_inventory(
    db, item_id: int, warehouse_id: int, qty: int,
) -> None:
    inv_rows = db.execute(
        text(
            """
            SELECT inv.inventory_id, inv.quantity_on_hand,
                   inv.quantity_allocated
              FROM inventory inv
             WHERE inv.item_id = :iid AND inv.warehouse_id = :wid
               AND inv.quantity_allocated > 0
             ORDER BY inv.inventory_id ASC
             FOR UPDATE OF inv
            """
        ),
        {"iid": item_id, "wid": warehouse_id},
    ).fetchall()
    remaining = qty
    for ir in inv_rows:
        if remaining <= 0:
            break
        give = min(remaining, ir.quantity_allocated, ir.quantity_on_hand)
        if give == 0:
            continue
        db.execute(
            text(
                """
                UPDATE inventory
                   SET quantity_allocated = quantity_allocated - :delta,
                       quantity_on_hand   = quantity_on_hand   - :delta,
                       updated_at = NOW()
                 WHERE inventory_id = :inv_id
                """
            ),
            {"delta": give, "inv_id": ir.inventory_id},
        )
        remaining -= give
    if remaining > 0:
        raise ValueError(
            f"source inventory under-funded: still {remaining} units to "
            f"deduct for item_id={item_id} at warehouse_id={warehouse_id}"
        )


def _credit_destination_inventory(
    db, item_id: int, dest_warehouse_id: int, qty: int,
) -> None:
    bin_row = db.execute(
        text(
            """
            SELECT bin_id FROM bins
             WHERE warehouse_id = :wid
               AND bin_type = 'Staging'
             ORDER BY bin_id ASC LIMIT 1
            """
        ),
        {"wid": dest_warehouse_id},
    ).fetchone()
    if not bin_row:
        raise ValueError(
            f"destination warehouse_id={dest_warehouse_id} has no "
            f"Staging bin; add one before approving the transfer."
        )
    bin_id = bin_row.bin_id
    existing = db.execute(
        text(
            """
            SELECT inventory_id FROM inventory
             WHERE item_id = :iid AND bin_id = :bid AND lot_number IS NULL
             FOR UPDATE
            """
        ),
        {"iid": item_id, "bid": bin_id},
    ).fetchone()
    if existing:
        db.execute(
            text(
                "UPDATE inventory "
                "   SET quantity_on_hand = quantity_on_hand + :qty, "
                "       updated_at = NOW() "
                " WHERE inventory_id = :inv_id"
            ),
            {"qty": qty, "inv_id": existing.inventory_id},
        )
    else:
        db.execute(
            text(
                "INSERT INTO inventory "
                "(item_id, bin_id, warehouse_id, quantity_on_hand) "
                "VALUES (:iid, :bid, :wid, :qty)"
            ),
            {
                "iid": item_id, "bid": bin_id,
                "wid": dest_warehouse_id, "qty": qty,
            },
        )


@admin_bp.route(
    "/transfer-orders/<int:to_id>/approvals/<int:approval_id>/approve",
    methods=["POST"],
)
@require_auth
@require_admin_or_page_permission("transfer-orders")
@with_db
def approve_transfer_order_approval(to_id, approval_id):
    approval = g.db.execute(
        text(
            """
            SELECT to_approval_id, to_id, submitted_by, status,
                   approved_by, lines_snapshot, external_id
              FROM transfer_order_approvals
             WHERE to_approval_id = :aid AND to_id = :tid
             FOR UPDATE
            """
        ),
        {"aid": approval_id, "tid": to_id},
    ).fetchone()
    if not approval:
        return jsonify({"error": "Registro de aprovação não encontrado"}), 404
    if approval.status != TO_APPROVAL_PENDING:
        return jsonify({
            "error": "approval_not_pending",
            "current_status": approval.status,
            "approved_by": approval.approved_by,
        }), 409

    if (_self_approval_blocked(g.db)
            and approval.submitted_by == g.current_user["username"]):
        return jsonify({
            "error": "self_approval_blocked",
            "submitted_by": approval.submitted_by,
            "detail": (
                "app_settings.transfer_order_block_self_approval está TRUE; outro administrador deve aprovar este envio."
            ),
        }), 403

    header = g.db.execute(
        text(
            "SELECT to_id, to_number, status, source_warehouse_id, "
            "       destination_warehouse_id, external_id "
            "  FROM transfer_orders WHERE to_id = :tid FOR UPDATE"
        ),
        {"tid": to_id},
    ).fetchone()
    if not header:
        return jsonify({"error": "Ordem de transferência não encontrada"}), 404

    snapshot_lines = (approval.lines_snapshot or {}).get("lines", []) or []
    if not snapshot_lines:
        return jsonify({
            "error": "approval_snapshot_empty",
            "detail": "O registro de aprovação não tem snapshot das linhas; nada a aprovar.",
        }), 422

    snapshot_lines.sort(key=lambda r: r["item_id"])

    event_lines = []
    try:
        for snap in snapshot_lines:
            line_id = snap["to_line_id"]
            item_id = snap["item_id"]
            qty = int(snap["picked_in_snapshot"])
            if qty <= 0:
                continue
            g.db.execute(
                text(
                    """
                    UPDATE transfer_order_lines
                       SET approved_qty = approved_qty + :qty,
                           status = CASE
                               WHEN approved_qty + :qty = picked_qty
                                    AND picked_qty = committed_qty
                                    THEN 'APPROVED'
                               ELSE status
                           END
                     WHERE to_line_id = :lid
                    """
                ),
                {"qty": qty, "lid": line_id},
            )
            _decrement_source_inventory(
                g.db, item_id, header.source_warehouse_id, qty,
            )
            _credit_destination_inventory(
                g.db, item_id, header.destination_warehouse_id, qty,
            )
            item_external = g.db.execute(
                text("SELECT external_id FROM items WHERE item_id = :iid"),
                {"iid": item_id},
            ).fetchone()
            item_source_external_id = (
                resolve_source_external_id(g.db, "item", item_external.external_id)
                or str(item_external.external_id)
            )
            event_lines.append({
                "item_external_id": item_source_external_id,
                "quantity": qty,
            })
    except ValueError as exc:
        g.db.rollback()
        return jsonify({"error": "approval_failed", "detail": str(exc)}), 409

    approved_at = datetime.now(timezone.utc)
    g.db.execute(
        text(
            """
            UPDATE transfer_order_approvals
               SET status = :st, approved_by = :by, approved_at = :at
             WHERE to_approval_id = :aid
            """
        ),
        {
            "st": TO_APPROVAL_APPROVED,
            "by": g.current_user["username"],
            "at": approved_at,
            "aid": approval_id,
        },
    )

    write_audit_log(
        g.db,
        action_type=ACTION_TO_APPROVED,
        entity_type="TO_APPROVAL",
        entity_id=approval_id,
        user_id=g.current_user["username"],
        warehouse_id=header.source_warehouse_id,
        details={
            "to_id": to_id,
            "to_number": header.to_number,
            "line_count": len(event_lines),
        },
    )

    closed = False
    if evaluate_to_closure(g.db, to_id):
        g.db.execute(
            text(
                "UPDATE transfer_orders "
                "   SET status = :st, updated_at = NOW() "
                " WHERE to_id = :tid"
            ),
            {"st": TO_STATUS_CLOSED, "tid": to_id},
        )
        write_audit_log(
            g.db,
            action_type=ACTION_TO_CLOSED,
            entity_type="TO",
            entity_id=to_id,
            user_id=g.current_user["username"],
            warehouse_id=header.source_warehouse_id,
            details={"to_number": header.to_number},
        )
        closed = True

    if event_lines:
        emit_event(
            g.db,
            event_type="inventorytransfer.completed",
            event_version=1,
            aggregate_type="inventory_transfer",
            aggregate_id=approval_id,
            aggregate_external_id=approval.external_id,
            warehouse_id=header.destination_warehouse_id,
            source_txn_id=getattr(g, "source_txn_id", None) or str(uuid.uuid4()),
            payload={
                "transfer_external_id": str(approval.external_id),
                "from_warehouse_id": header.source_warehouse_id,
                "to_warehouse_id": header.destination_warehouse_id,
                "lines": event_lines,
                "completed_at": approved_at.isoformat().replace(
                    "+00:00", "Z",
                ),
            },
        )
    g.db.commit()
    return jsonify({
        "to_approval_id": approval_id,
        "status": "APPROVED",
        "to_closed": closed,
        "line_count": len(event_lines),
    })


@admin_bp.route(
    "/transfer-orders/<int:to_id>/approvals/<int:approval_id>/reject",
    methods=["POST"],
)
@require_auth
@require_admin_or_page_permission("transfer-orders")
@with_db
def reject_transfer_order_approval(to_id, approval_id):
    body = request.get_json() or {}
    rejection_reason = (body.get("rejection_reason") or "").strip()[:1000]
    approval = g.db.execute(
        text(
            """
            SELECT to_approval_id, to_id, submitted_by, status, external_id
              FROM transfer_order_approvals
             WHERE to_approval_id = :aid AND to_id = :tid
             FOR UPDATE
            """
        ),
        {"aid": approval_id, "tid": to_id},
    ).fetchone()
    if not approval:
        return jsonify({"error": "Registro de aprovação não encontrado"}), 404
    if approval.status != TO_APPROVAL_PENDING:
        return jsonify({
            "error": "approval_not_pending",
            "current_status": approval.status,
        }), 409

    rejected_at = datetime.now(timezone.utc)
    g.db.execute(
        text(
            """
            UPDATE transfer_order_approvals
               SET status = :st, rejected_at = :at,
                   rejection_reason = :reason
             WHERE to_approval_id = :aid
            """
        ),
        {
            "st": TO_APPROVAL_REJECTED,
            "at": rejected_at,
            "reason": rejection_reason or None,
            "aid": approval_id,
        },
    )

    header = g.db.execute(
        text(
            "SELECT to_number, source_warehouse_id "
            "  FROM transfer_orders WHERE to_id = :tid"
        ),
        {"tid": to_id},
    ).fetchone()

    write_audit_log(
        g.db,
        action_type=ACTION_TO_REJECTED,
        entity_type="TO_APPROVAL",
        entity_id=approval_id,
        user_id=g.current_user["username"],
        warehouse_id=header.source_warehouse_id if header else None,
        details={
            "to_id": to_id,
            "to_number": header.to_number if header else None,
            "submitted_by": approval.submitted_by,
            "rejection_reason": rejection_reason or None,
        },
    )
    g.db.commit()
    return jsonify({
        "to_approval_id": approval_id,
        "status": "REJECTED",
    })
