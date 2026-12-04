SET lock_timeout = '5s';
SET statement_timeout = '60s';

BEGIN;

ALTER TABLE sales_orders
    ADD COLUMN IF NOT EXISTS order_total            NUMERIC(12,2),
    ADD COLUMN IF NOT EXISTS customer_shipping_paid NUMERIC(12,2);

COMMIT;
