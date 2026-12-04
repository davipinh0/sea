BEGIN;

ALTER TABLE sales_orders
    ADD COLUMN IF NOT EXISTS billing_address  TEXT,
    ADD COLUMN IF NOT EXISTS shipping_address TEXT;

COMMIT;
