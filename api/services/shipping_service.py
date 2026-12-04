import uuid
from datetime import timezone

from sqlalchemy import text

from services.audit_service import write_audit_log
from services.events_service import emit_event, get_user_external_id, resolve_source_external_id

from constants import (
    SO_PICKED,
    SO_PACKED,
    SO_SHIPPED,
    ACTION_SHIP,
    ACTION_SHIP_VOID,
    TASK_PICKED,
    TASK_SHORT,
    order_type_allows_fulfillment_ops,
)


def require_packing_before_shipping(db) -> bool:
    row = db.execute(
        text("SELECT value FROM app_settings WHERE key = 'require_packing_before_shipping'")
    ).fetchone()
    return not row or row.value != "false"


_CARRIER_TOKENS = (
    ("usps", "USPS"),
    ("ups", "UPS"),
    ("fedex", "FedEx"),
    ("fed ex", "FedEx"),
    ("dhl", "DHL"),
    ("amazon", "Amazon"),
)


def carrier_from_ship_method(ship_method):
    haystack = (ship_method or "").lower()
    for token, label in _CARRIER_TOKENS:
        if token in haystack:
            return label
    return "Other"


def _detect_silent_shortfall(db, so_id):
    return db.execute(
        text(
            """
            SELECT sol.so_line_id, i.sku, sol.quantity_ordered, sol.quantity_picked
              FROM sales_order_lines sol
              JOIN items i ON i.item_id = sol.item_id
             WHERE sol.so_id = :so_id
               AND sol.quantity_picked < sol.quantity_ordered
               AND NOT EXISTS (
                   SELECT 1 FROM pick_tasks pt
                    WHERE pt.so_line_id = sol.so_line_id
                      AND pt.status = :short
               )
               AND NOT EXISTS (
                   SELECT 1 FROM wave_pick_breakdown wb
                    WHERE wb.so_line_id = sol.so_line_id
                      AND wb.short_quantity > 0
               )
             ORDER BY sol.so_line_id
            """
        ),
        {"so_id": so_id, "short": TASK_SHORT},
    ).fetchall()


def _shortfall_message(silently_short):
    first = silently_short[0]
    more = "" if len(silently_short) == 1 else f" (+{len(silently_short) - 1} more)"
    return (
        "Cannot ship - line under-picked with no short-close marker: "
        f"sku={first.sku} ordered={first.quantity_ordered} picked={first.quantity_picked}{more}"
    )


def _assert_no_silent_shortfall(db, so_id):
    silently_short = _detect_silent_shortfall(db, so_id)
    if silently_short:
        raise ValueError(_shortfall_message(silently_short))


def _emit_ship_confirmed(
    db,
    *,
    so_id,
    so_external_id,
    warehouse_id,
    tracking_number,
    carrier,
    ship_method,
    source_txn_id,
    username,
    shipped_at,
):
    pack_lines = db.execute(
        text(
            """
            SELECT
                COALESCE(csm.source_id, CAST(i.external_id AS TEXT)) AS item_external_id,
                -- Units in the package = what shipped. quantity_shipped is set
                -- to quantity_picked, and a ship from PICKED (no pack step)
                -- leaves quantity_packed at 0. Report the picked floor so the
                -- wire payload never under-reports; identical to quantity_packed
                -- in the normal pack-first flow where packed == picked.
                GREATEST(COALESCE(sol.quantity_packed, 0), COALESCE(sol.quantity_picked, 0)) AS quantity_packed
              FROM sales_order_lines sol
              JOIN items i ON i.item_id = sol.item_id
              LEFT JOIN cross_system_mappings csm
                ON csm.canonical_id = i.external_id
                AND csm.source_type = 'item'
             WHERE sol.so_id = :sid
             ORDER BY sol.line_number
            """
        ),
        {"sid": so_id},
    ).fetchall()
    stats = db.execute(
        text(
            """
            SELECT COALESCE(SUM(i.weight_lbs * sol.quantity_picked), 0) AS total_weight
              FROM sales_order_lines sol
              JOIN items i ON i.item_id = sol.item_id
             WHERE sol.so_id = :sid
            """
        ),
        {"sid": so_id},
    ).fetchone()
    so_external_id_str = str(so_external_id)
    so_source_external_id = (
        resolve_source_external_id(db, "sales_order", so_external_id)
        or so_external_id_str
    )
    emit_event(
        db,
        event_type="ship.confirmed",
        event_version=1,
        aggregate_type="sales_order",
        aggregate_id=so_id,
        aggregate_external_id=so_external_id,
        warehouse_id=warehouse_id,
        source_txn_id=source_txn_id,
        payload={
            "sales_order_external_id": so_source_external_id,
            "tracking_numbers": (
                [tracking_number] if (tracking_number and tracking_number.strip()) else []
            ),
            "carrier": carrier,
            "service_level": ship_method,
            "packages": [
                {
                    "package_external_id": f"{so_external_id_str}-pkg-1",
                    "weight_lb": float(stats.total_weight) if stats.total_weight is not None else None,
                    "dimensions_in": None,
                    "lines": [
                        {
                            "item_external_id": str(line.item_external_id),
                            "quantity_packed": line.quantity_packed,
                        }
                        for line in pack_lines
                    ],
                },
            ],
            "completed_by_user_external_id": get_user_external_id(db, username),
            "completed_at": shipped_at.astimezone(timezone.utc).isoformat().replace("+00:00", "Z"),
        },
    )


def record_ship(
    db,
    *,
    so_id,
    so_number,
    so_external_id,
    warehouse_id,
    tracking_number,
    carrier,
    ship_method,
    username,
    source_txn_id,
    pre_ship_status=None,
    shipping_cost=None,
    shipped_at_override=None,
    audit_details_extra=None,
):
    _assert_no_silent_shortfall(db, so_id)

    result = db.execute(
        text(
            """
            INSERT INTO item_fulfillments (so_id, warehouse_id, tracking_number, carrier, ship_method, shipped_by, status, external_id, pre_ship_status, shipping_cost, shipped_at)
            VALUES (:so_id, :wh, :tracking, :carrier, :ship_method, :shipped_by, :shipped_status, :ext_id, :pre_status, :ship_cost, COALESCE(CAST(:shipped_at_override AS timestamptz), NOW()))
            RETURNING fulfillment_id, shipped_at
            """
        ),
        {
            "so_id": so_id,
            "wh": warehouse_id,
            "tracking": tracking_number,
            "carrier": carrier,
            "ship_method": ship_method,
            "shipped_by": username,
            "shipped_status": SO_SHIPPED,
            "ext_id": str(uuid.uuid4()),
            "pre_status": pre_ship_status,
            "ship_cost": shipping_cost,
            "shipped_at_override": shipped_at_override,
        },
    )
    fulfillment_row = result.fetchone()
    fulfillment_id = fulfillment_row.fulfillment_id
    shipped_at = fulfillment_row.shipped_at

    so_lines = db.execute(
        text(
            """
            SELECT sol.so_line_id, sol.item_id, sol.quantity_picked
            FROM sales_order_lines sol
            WHERE sol.so_id = :so_id AND sol.quantity_picked > 0
            """
        ),
        {"so_id": so_id},
    ).fetchall()

    lines_shipped = 0
    total_quantity = 0

    for line in so_lines:
        pick_task = db.execute(
            text(
                """
                SELECT bin_id FROM pick_tasks
                WHERE so_id = :so_id AND item_id = :item_id AND status IN (:task_picked, :task_short)
                ORDER BY pick_task_id ASC
                LIMIT 1
                """
            ),
            {"so_id": so_id, "item_id": line.item_id, "task_picked": TASK_PICKED, "task_short": TASK_SHORT},
        ).fetchone()

        bin_id = pick_task.bin_id if pick_task else 1

        db.execute(
            text(
                """
                INSERT INTO item_fulfillment_lines (fulfillment_id, so_line_id, item_id, quantity_shipped, bin_id)
                VALUES (:fid, :sol_id, :item_id, :qty, :bin_id)
                """
            ),
            {
                "fid": fulfillment_id,
                "sol_id": line.so_line_id,
                "item_id": line.item_id,
                "qty": line.quantity_picked,
                "bin_id": bin_id,
            },
        )

        db.execute(
            text(
                "UPDATE sales_order_lines SET quantity_shipped = quantity_picked, status = :status WHERE so_line_id = :sol_id"
            ),
            {"sol_id": line.so_line_id, "status": SO_SHIPPED},
        )

        lines_shipped += 1
        total_quantity += line.quantity_picked

    db.execute(
        text(
            """
            UPDATE sales_orders
            SET status = :shipped_status, shipped_at = :so_shipped_at, carrier = :carrier, tracking_number = :tracking,
                ship_method = COALESCE(:ship_method, ship_method)
            WHERE so_id = :so_id
            """
        ),
        {
            "so_id": so_id,
            "carrier": carrier,
            "tracking": tracking_number,
            "ship_method": ship_method,
            "shipped_status": SO_SHIPPED,
            "so_shipped_at": shipped_at,
        },
    )

    audit_details = {
        "so_number": so_number,
        "tracking_number": tracking_number,
        "carrier": carrier,
        "fulfillment_id": fulfillment_id,
    }
    if shipping_cost is not None:
        audit_details["shipping_cost"] = float(shipping_cost)
    if audit_details_extra:
        audit_details.update(audit_details_extra)
    audit_log_id = write_audit_log(
        db,
        action_type=ACTION_SHIP,
        entity_type="SO",
        entity_id=so_id,
        user_id=username,
        warehouse_id=warehouse_id,
        details=audit_details,
    )

    _emit_ship_confirmed(
        db,
        so_id=so_id,
        so_external_id=so_external_id,
        warehouse_id=warehouse_id,
        tracking_number=tracking_number,
        carrier=carrier,
        ship_method=ship_method,
        source_txn_id=source_txn_id,
        username=username,
        shipped_at=shipped_at,
    )

    return {
        "fulfillment_id": fulfillment_id,
        "shipped_at": shipped_at,
        "lines_shipped": lines_shipped,
        "total_quantity": total_quantity,
        "audit_log_id": audit_log_id,
    }


class AdminShipError(Exception):

    def __init__(self, message, kind, **context):
        super().__init__(message)
        self.kind = kind
        self.context = context


_ADMIN_SHIPPABLE_STATUSES = (SO_PICKED, SO_PACKED, SO_SHIPPED)


def record_admin_ship(db, *, so_id, username, source_txn_id, acknowledge_shortfall=False):
    so = db.execute(
        text(
            "SELECT so_id, so_number, external_id, warehouse_id, status, "
            "       order_type, shipped_at, carrier, tracking_number, ship_method "
            "  FROM sales_orders WHERE so_id = :sid FOR UPDATE"
        ),
        {"sid": so_id},
    ).fetchone()
    if so is None:
        raise AdminShipError(f"sales order {so_id} not found", kind="not_found")
    if not order_type_allows_fulfillment_ops(so.order_type):
        raise AdminShipError(
            "cannot admin-ship a return SO",
            kind="not_eligible",
            order_type=so.order_type,
        )
    if so.status not in _ADMIN_SHIPPABLE_STATUSES:
        raise AdminShipError(
            f"SO must be PICKED, PACKED or SHIPPED to admin-ship (current: {so.status})",
            kind="wrong_status",
            current_status=so.status,
        )

    existing = db.execute(
        text(
            "SELECT 1 FROM item_fulfillments "
            "WHERE so_id = :sid AND status != 'VOIDED' LIMIT 1"
        ),
        {"sid": so_id},
    ).fetchone()
    if existing:
        raise AdminShipError(
            "SO already has a fulfillment; nothing to correct",
            kind="already_fulfilled",
        )

    if not acknowledge_shortfall:
        shortfall = _detect_silent_shortfall(db, so_id)
        if shortfall:
            raise AdminShipError(
                _shortfall_message(shortfall),
                kind="silent_shortfall",
                lines=[
                    {
                        "sku": r.sku,
                        "ordered": r.quantity_ordered,
                        "picked": r.quantity_picked,
                    }
                    for r in shortfall
                ],
            )

    shippable = db.execute(
        text(
            """
            SELECT so_line_id, item_id, quantity_picked, quantity_shipped
              FROM sales_order_lines
             WHERE so_id = :sid AND quantity_picked > quantity_shipped
             ORDER BY so_line_id
            """
        ),
        {"sid": so_id},
    ).fetchall()
    if not shippable:
        raise AdminShipError(
            "no shippable lines (nothing picked-but-unshipped)",
            kind="nothing_to_ship",
        )

    fulfillment = db.execute(
        text(
            """
            INSERT INTO item_fulfillments
                (so_id, warehouse_id, tracking_number, carrier, ship_method,
                 shipped_by, status, external_id, pre_ship_status, shipped_at)
            VALUES
                (:sid, :wh, :tracking, :carrier, :ship_method,
                 :user, :shipped_status, :ext, :pre_status,
                 COALESCE(CAST(:existing_shipped_at AS timestamptz), NOW()))
            RETURNING fulfillment_id, shipped_at
            """
        ),
        {
            "sid": so_id,
            "wh": so.warehouse_id,
            "tracking": so.tracking_number,
            "carrier": so.carrier,
            "ship_method": so.ship_method,
            "user": username,
            "shipped_status": SO_SHIPPED,
            "ext": str(uuid.uuid4()),
            "pre_status": so.status,
            "existing_shipped_at": so.shipped_at,
        },
    ).fetchone()
    fulfillment_id = fulfillment.fulfillment_id
    shipped_at = fulfillment.shipped_at

    fallback_bin = db.execute(
        text(
            "SELECT bin_id FROM bins "
            " WHERE warehouse_id = :wh AND is_active "
            " ORDER BY bin_id ASC LIMIT 1"
        ),
        {"wh": so.warehouse_id},
    ).fetchone()

    lines_shipped = 0
    total_quantity = 0
    for line in shippable:
        pick_task = db.execute(
            text(
                """
                SELECT bin_id FROM pick_tasks
                 WHERE so_id = :sid AND item_id = :iid AND status IN (:picked, :short)
                 ORDER BY pick_task_id ASC LIMIT 1
                """
            ),
            {"sid": so_id, "iid": line.item_id, "picked": TASK_PICKED, "short": TASK_SHORT},
        ).fetchone()
        if pick_task:
            bin_id = pick_task.bin_id
        elif fallback_bin is not None:
            bin_id = fallback_bin.bin_id
        else:
            raise AdminShipError(
                f"warehouse {so.warehouse_id} has no active bin to record the fulfillment",
                kind="no_bin",
            )
        newly_shipped = line.quantity_picked - line.quantity_shipped
        db.execute(
            text(
                """
                INSERT INTO item_fulfillment_lines
                    (fulfillment_id, so_line_id, item_id, quantity_shipped, bin_id)
                VALUES (:fid, :sol, :iid, :qty, :bin)
                """
            ),
            {"fid": fulfillment_id, "sol": line.so_line_id, "iid": line.item_id,
             "qty": newly_shipped, "bin": bin_id},
        )
        db.execute(
            text(
                "UPDATE sales_order_lines SET quantity_shipped = quantity_picked, "
                "status = :status WHERE so_line_id = :sol"
            ),
            {"status": SO_SHIPPED, "sol": line.so_line_id},
        )
        lines_shipped += 1
        total_quantity += newly_shipped

    db.execute(
        text(
            "UPDATE sales_orders SET status = :status, "
            "shipped_at = COALESCE(shipped_at, :shipped_at) WHERE so_id = :sid"
        ),
        {"status": SO_SHIPPED, "shipped_at": shipped_at, "sid": so_id},
    )

    audit_log_id = write_audit_log(
        db,
        action_type=ACTION_SHIP,
        entity_type="SO",
        entity_id=so_id,
        user_id=username,
        warehouse_id=so.warehouse_id,
        details={
            "so_number": so.so_number,
            "fulfillment_id": fulfillment_id,
            "source": "admin_ship",
            "lines_shipped": lines_shipped,
            "total_quantity": total_quantity,
        },
    )

    if so.status != SO_SHIPPED:
        _emit_ship_confirmed(
            db,
            so_id=so_id,
            so_external_id=so.external_id,
            warehouse_id=so.warehouse_id,
            tracking_number=so.tracking_number,
            carrier=carrier_from_ship_method(so.ship_method),
            ship_method=so.ship_method,
            source_txn_id=source_txn_id,
            username=username,
            shipped_at=shipped_at,
        )

    return {
        "fulfillment_id": fulfillment_id,
        "shipped_at": shipped_at,
        "lines_shipped": lines_shipped,
        "total_quantity": total_quantity,
        "audit_log_id": audit_log_id,
    }


def record_void_ship(
    db,
    *,
    so_id,
    so_number,
    so_external_id,
    warehouse_id,
    fulfillment_id,
    pre_ship_status,
    operator_username,
    operator_external_id,
    reason,
    source_txn_id,
    audit_details_extra=None,
):
    if pre_ship_status == SO_SHIPPED:
        db.execute(
            text("UPDATE sales_orders SET status = :pre WHERE so_id = :so_id"),
            {"pre": pre_ship_status, "so_id": so_id},
        )
    else:
        db.execute(
            text(
                """
                UPDATE sales_orders
                   SET status          = :pre,
                       tracking_number = NULL,
                       carrier         = NULL,
                       shipped_at      = NULL
                 WHERE so_id = :so_id
                """
            ),
            {"pre": pre_ship_status, "so_id": so_id},
        )

    voided_row = db.execute(
        text(
            """
            UPDATE item_fulfillments
               SET status      = 'VOIDED',
                   voided_at   = NOW(),
                   voided_by   = :user,
                   void_reason = :reason
             WHERE fulfillment_id = :fid
             RETURNING voided_at
            """
        ),
        {"user": operator_username, "reason": reason, "fid": fulfillment_id},
    ).fetchone()
    voided_at = voided_row.voided_at

    db.execute(
        text(
            """
            UPDATE sales_order_lines
               SET quantity_shipped = 0,
                   status           = :pre
             WHERE so_id = :so_id
            """
        ),
        {"pre": pre_ship_status, "so_id": so_id},
    )

    audit_details = {
        "so_number": so_number,
        "fulfillment_id": fulfillment_id,
        "reason": reason,
        "reverted_to_status": pre_ship_status,
    }
    if audit_details_extra:
        audit_details.update(audit_details_extra)
    audit_log_id = write_audit_log(
        db,
        action_type=ACTION_SHIP_VOID,
        entity_type="SO",
        entity_id=so_id,
        user_id=operator_username,
        warehouse_id=warehouse_id,
        details=audit_details,
    )

    emit_event(
        db,
        event_type="ship.voided",
        event_version=1,
        aggregate_type="sales_order",
        aggregate_id=so_id,
        aggregate_external_id=so_external_id,
        warehouse_id=warehouse_id,
        source_txn_id=source_txn_id,
        payload={
            "sales_order_external_id": str(so_external_id),
            "voided_at": voided_at.astimezone(timezone.utc).isoformat().replace("+00:00", "Z"),
            "voided_by_user_external_id": str(operator_external_id),
            "reason": reason,
            "reverted_to_status": pre_ship_status,
        },
    )

    return {
        "voided_at": voided_at,
        "audit_log_id": audit_log_id,
        "reverted_to_status": pre_ship_status,
    }
