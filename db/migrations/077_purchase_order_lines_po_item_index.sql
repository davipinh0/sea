SET lock_timeout = '5s';
SET statement_timeout = '120s';

BEGIN;

CREATE INDEX IF NOT EXISTS ix_purchase_order_lines_po_item
    ON purchase_order_lines (po_id, item_id);

DROP INDEX IF EXISTS ix_purchase_order_lines_po;

COMMIT;
