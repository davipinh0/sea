SET lock_timeout = '5s';
SET statement_timeout = '60s';

BEGIN;

ALTER TABLE sales_orders
    DROP COLUMN IF EXISTS billing_address,
    DROP COLUMN IF EXISTS shipping_address;

ALTER TABLE sales_orders
    ADD COLUMN IF NOT EXISTS billing_address_name        VARCHAR(200),
    ADD COLUMN IF NOT EXISTS billing_address_line1       VARCHAR(200),
    ADD COLUMN IF NOT EXISTS billing_address_line2       VARCHAR(200),
    ADD COLUMN IF NOT EXISTS billing_address_city        VARCHAR(100),
    ADD COLUMN IF NOT EXISTS billing_address_state       VARCHAR(100),
    ADD COLUMN IF NOT EXISTS billing_address_postal_code VARCHAR(32),
    ADD COLUMN IF NOT EXISTS billing_address_country     VARCHAR(64),
    ADD COLUMN IF NOT EXISTS billing_address_phone       VARCHAR(64),
    ADD COLUMN IF NOT EXISTS shipping_address_name        VARCHAR(200),
    ADD COLUMN IF NOT EXISTS shipping_address_line1       VARCHAR(200),
    ADD COLUMN IF NOT EXISTS shipping_address_line2       VARCHAR(200),
    ADD COLUMN IF NOT EXISTS shipping_address_city        VARCHAR(100),
    ADD COLUMN IF NOT EXISTS shipping_address_state       VARCHAR(100),
    ADD COLUMN IF NOT EXISTS shipping_address_postal_code VARCHAR(32),
    ADD COLUMN IF NOT EXISTS shipping_address_country     VARCHAR(64),
    ADD COLUMN IF NOT EXISTS shipping_address_phone       VARCHAR(64);

COMMIT;
