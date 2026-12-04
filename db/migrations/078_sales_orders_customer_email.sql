SET lock_timeout = '5s';
SET statement_timeout = '60s';

BEGIN;

ALTER TABLE sales_orders
    ADD COLUMN IF NOT EXISTS customer_email VARCHAR(255);

COMMENT ON COLUMN sales_orders.customer_email IS
    'Customer email for display on the SO. Supplied by the POS checkout and, when present, the inbound mapping. Free-text, nullable. (mig 078)';

COMMIT;
