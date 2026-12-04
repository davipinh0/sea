from flask import g, jsonify, request
from sqlalchemy import text

from constants import BATCH_OPEN, BATCH_IN_PROGRESS, TASK_PICKED, TASK_SHORT
from middleware.auth_middleware import (
    check_warehouse_access,
    require_admin_or_page_permission,
    require_auth,
)
from middleware.db import with_db
from routes.admin import admin_bp
from services.picking_service import full_revert_batch


def _iso(dt):
    return dt.isoformat() if dt else None


@admin_bp.route("/pick-batches", methods=["GET"])
@require_auth
@require_admin_or_page_permission("picking-batches")
@with_db
def list_pick_batches():
    warehouse_id = request.args.get("warehouse_id", type=int)
    if warehouse_id is None:
        return jsonify({"error": "warehouse_id é obrigatório"}), 400
    ok, denied = check_warehouse_access(warehouse_id)
    if not ok:
        return denied

    batches = g.db.execute(
        text(
            """
            SELECT pb.batch_id, pb.batch_number, pb.status, pb.assigned_to,
                   pb.created_at, pb.started_at, pb.warehouse_id,
                   EXISTS (
                       SELECT 1 FROM pick_tasks pt
                        WHERE pt.batch_id = pb.batch_id
                          AND pt.to_id IS NOT NULL
                   ) AS is_to,
                   (SELECT COUNT(*) FROM pick_tasks pt
                     WHERE pt.batch_id = pb.batch_id) AS total_tasks,
                   (SELECT COUNT(*) FROM pick_tasks pt
                     WHERE pt.batch_id = pb.batch_id
                       AND pt.status IN (:t_picked, :t_short)) AS completed_tasks
              FROM pick_batches pb
             WHERE pb.warehouse_id = :wh
               AND pb.status IN (:b_open, :b_inprog)
             ORDER BY pb.created_at ASC
            """
        ),
        {
            "wh": warehouse_id,
            "b_open": BATCH_OPEN,
            "b_inprog": BATCH_IN_PROGRESS,
            "t_picked": TASK_PICKED,
            "t_short": TASK_SHORT,
        },
    ).fetchall()

    batch_ids = [b.batch_id for b in batches]
    orders_by_batch = {}
    to_number_by_batch = {}
    if batch_ids:
        for row in g.db.execute(
            text(
                """
                SELECT pbo.batch_id, so.so_number
                  FROM pick_batch_orders pbo
                  JOIN sales_orders so ON so.so_id = pbo.so_id
                 WHERE pbo.batch_id = ANY(:ids)
                 ORDER BY pbo.batch_id, so.so_number
                """
            ),
            {"ids": batch_ids},
        ).fetchall():
            orders_by_batch.setdefault(row.batch_id, []).append(row.so_number)

        for row in g.db.execute(
            text(
                """
                SELECT DISTINCT pt.batch_id, o.to_number
                  FROM pick_tasks pt
                  JOIN transfer_orders o ON o.to_id = pt.to_id
                 WHERE pt.batch_id = ANY(:ids)
                """
            ),
            {"ids": batch_ids},
        ).fetchall():
            to_number_by_batch[row.batch_id] = row.to_number

    result = []
    for b in batches:
        total = int(b.total_tasks or 0)
        completed = int(b.completed_tasks or 0)
        result.append({
            "batch_id": b.batch_id,
            "batch_number": b.batch_number,
            "status": b.status,
            "kind": "TO" if b.is_to else "SO",
            "assigned_to": b.assigned_to,
            "created_at": _iso(b.created_at),
            "started_at": _iso(b.started_at),
            "warehouse_id": b.warehouse_id,
            "total_tasks": total,
            "completed_tasks": completed,
            "pending_tasks": total - completed,
            "orders": orders_by_batch.get(b.batch_id, []),
            "to_number": to_number_by_batch.get(b.batch_id),
        })

    return jsonify({"pick_batches": result})


@admin_bp.route("/pick-batches/<int:batch_id>/delete", methods=["POST"])
@require_auth
@require_admin_or_page_permission("picking-batches")
@with_db
def delete_pick_batch(batch_id):
    batch = g.db.execute(
        text(
            "SELECT batch_id, status, warehouse_id FROM pick_batches "
            " WHERE batch_id = :bid"
        ),
        {"bid": batch_id},
    ).fetchone()
    if not batch:
        return jsonify({"error": "Lote não encontrado"}), 404

    ok, denied = check_warehouse_access(batch.warehouse_id)
    if not ok:
        return denied

    is_to = g.db.execute(
        text(
            "SELECT EXISTS (SELECT 1 FROM pick_tasks "
            " WHERE batch_id = :bid AND to_id IS NOT NULL)"
        ),
        {"bid": batch_id},
    ).scalar()
    if is_to:
        return jsonify({
            "error": "to_batch_not_deletable",
            "detail": (
                "Este é um lote de separação de ordem de transferência. Libere-o na tela Ordens de transferência, não aqui."
            ),
        }), 409

    freed = g.db.execute(
        text(
            """
            SELECT so.so_number
              FROM pick_batch_orders pbo
              JOIN sales_orders so ON so.so_id = pbo.so_id
             WHERE pbo.batch_id = :bid
             ORDER BY so.so_number
            """
        ),
        {"bid": batch_id},
    ).fetchall()

    result = full_revert_batch(
        g.db, batch_id=batch_id, username=g.current_user["username"],
    )
    g.db.commit()

    return jsonify({
        "message": "Lote liberado",
        "batch_id": batch_id,
        "released_tasks": result["released_tasks"],
        "released_orders": [r.so_number for r in freed],
    })
