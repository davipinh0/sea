BEGIN;

ALTER TABLE inbound_sales_orders     ALTER COLUMN source_payload DROP NOT NULL;
ALTER TABLE inbound_items            ALTER COLUMN source_payload DROP NOT NULL;
ALTER TABLE inbound_customers        ALTER COLUMN source_payload DROP NOT NULL;
ALTER TABLE inbound_vendors          ALTER COLUMN source_payload DROP NOT NULL;
ALTER TABLE inbound_purchase_orders  ALTER COLUMN source_payload DROP NOT NULL;

COMMIT;
