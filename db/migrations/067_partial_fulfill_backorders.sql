SET lock_timeout = '5s';
SET statement_timeout = '60s';

BEGIN;

ALTER TABLE sales_orders
    ADD COLUMN IF NOT EXISTS backorder_opened_at      TIMESTAMPTZ,
    ADD COLUMN IF NOT EXISTS backorder_fulfillable_at TIMESTAMPTZ,
    ADD COLUMN IF NOT EXISTS cancellation_reason      VARCHAR(50);

DO $$
BEGIN
    IF EXISTS (
        SELECT 1 FROM pg_constraint WHERE conname = 'sales_orders_order_type_check'
    ) THEN
        ALTER TABLE sales_orders DROP CONSTRAINT sales_orders_order_type_check;
    END IF;

    ALTER TABLE sales_orders
        ADD CONSTRAINT sales_orders_order_type_check
        CHECK (order_type IN ('sale','refund','backorder'));
END $$;

COMMENT ON COLUMN sales_orders.status IS
    'Lifecycle: OPEN, PICKED, PACKED, SHIPPED, CANCELLED, FRAUD_REVIEW, WAITING_STOCK. Enforced by api/constants.py, not by a DB CHECK. WAITING_STOCK (mig 067) is a backorder-only off-ramp; a BO flips to OPEN when receipt.completed makes all its lines satisfiable.';

COMMENT ON COLUMN sales_order_lines.status IS
    'Lifecycle: PENDING, PICKED, PACKED, SHIPPED. ALLOCATED retired in mig 058 (never written by app code).';

COMMENT ON COLUMN inventory_adjustments.reason_code IS
    'Reason for the adjustment. App-enforced enum (no DB CHECK): CYCLE_COUNT, DAMAGE, FOUND, LOST, CORRECTION, SHORT. SHORT (mig 067) is written by /partial-fulfill when on-hand stock exists for a shorted line.';

COMMENT ON COLUMN sales_orders.cancellation_reason IS
    'On a CANCELLED SO, the reason the cancel was issued. App-enforced enum (no DB CHECK): found, customer_asked, refunded, parent_cancelled, other. Set by /cancel-backorder (operator-supplied) or by the parent-cancel cascade in sales_order_service.cancel_sales_order (value: parent_cancelled). NULL on non-cancelled SOs and on cancels that predate mig 067.';

CREATE INDEX IF NOT EXISTS ix_sales_orders_waiting_stock
    ON sales_orders (warehouse_id, backorder_opened_at)
    WHERE status = 'WAITING_STOCK';

COMMIT;
