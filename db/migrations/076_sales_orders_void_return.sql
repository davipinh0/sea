SET lock_timeout = '5s';
SET statement_timeout = '60s';

BEGIN;

ALTER TABLE sales_orders
    ADD COLUMN IF NOT EXISTS voided_at TIMESTAMPTZ,
    ADD COLUMN IF NOT EXISTS voided_by VARCHAR(255);

COMMENT ON COLUMN sales_orders.voided_at IS
    'Soft-delete timestamp for a return SO (RMA) voided by an operator. NULL = live. The sales-order list endpoint excludes rows where this is set. (mig 076)';
COMMENT ON COLUMN sales_orders.voided_by IS
    'Username that voided the return SO; paired with the RETURN_VOID audit_log entry. (mig 076)';

COMMIT;
