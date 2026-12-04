SET lock_timeout = '5s';
SET statement_timeout = '60s';

BEGIN;

UPDATE sales_orders
   SET status = 'OPEN'
 WHERE status IN ('PICKING', 'PACKING', 'ALLOCATED');

UPDATE sales_order_lines
   SET status = 'PENDING'
 WHERE status = 'ALLOCATED';

COMMENT ON COLUMN sales_orders.status IS
    'Lifecycle: OPEN, PICKED, PACKED, SHIPPED, CANCELLED. Enforced by api/constants.py, not by a DB CHECK. PICKING/PACKING retired in mig 060; the picking state is derived from pick_batch_orders + pick_batches.status.';

COMMENT ON COLUMN sales_order_lines.status IS
    'Lifecycle: PENDING, PICKED, PACKED, SHIPPED. ALLOCATED retired in mig 060 (never written by app code).';

COMMIT;
