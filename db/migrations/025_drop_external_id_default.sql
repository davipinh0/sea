BEGIN;

ALTER TABLE users                 ALTER COLUMN external_id DROP DEFAULT;
ALTER TABLE items                 ALTER COLUMN external_id DROP DEFAULT;
ALTER TABLE bins                  ALTER COLUMN external_id DROP DEFAULT;
ALTER TABLE sales_orders          ALTER COLUMN external_id DROP DEFAULT;
ALTER TABLE purchase_orders       ALTER COLUMN external_id DROP DEFAULT;
ALTER TABLE item_receipts         ALTER COLUMN external_id DROP DEFAULT;
ALTER TABLE inventory_adjustments ALTER COLUMN external_id DROP DEFAULT;
ALTER TABLE bin_transfers         ALTER COLUMN external_id DROP DEFAULT;
ALTER TABLE cycle_counts          ALTER COLUMN external_id DROP DEFAULT;
ALTER TABLE item_fulfillments     ALTER COLUMN external_id DROP DEFAULT;

COMMIT;
