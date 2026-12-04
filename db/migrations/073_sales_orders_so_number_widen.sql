SET lock_timeout = '5s';
SET statement_timeout = '60s';

BEGIN;

ALTER TABLE sales_orders
    ALTER COLUMN so_number TYPE VARCHAR(128);

COMMENT ON COLUMN sales_orders.so_number IS
    'Human-readable SO number, UNIQUE. Widened to VARCHAR(128) (mig 073) to hold a post-fulfillment child (<orig>-REPLACEMENT / -EXCHANGE / -RMA / -REFUND) minted off a long reference / marketplace original. Matches dockd_idempotency.so_number(128).';

COMMIT;
