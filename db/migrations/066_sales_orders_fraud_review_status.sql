SET lock_timeout = '5s';
SET statement_timeout = '60s';

BEGIN;

COMMENT ON COLUMN sales_orders.status IS
    'Lifecycle: OPEN, PICKED, PACKED, SHIPPED, CANCELLED, FRAUD_REVIEW. PICKING/PACKING retired in mig 060. Enforced by api/constants.py, not by a DB CHECK.';

COMMIT;
