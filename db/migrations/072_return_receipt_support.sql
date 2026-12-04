SET lock_timeout = '5s';
SET statement_timeout = '60s';

BEGIN;

ALTER TABLE item_receipts
    ADD COLUMN IF NOT EXISTS so_id      INT REFERENCES sales_orders(so_id),
    ADD COLUMN IF NOT EXISTS so_line_id INT REFERENCES sales_order_lines(so_line_id);

ALTER TABLE sales_order_lines
    ADD COLUMN IF NOT EXISTS quantity_received INT NOT NULL DEFAULT 0;

COMMENT ON COLUMN item_receipts.so_id IS
    'For a return receipt, the return SO (order_type=return, the <orig>-RMA) the goods came back against. NULL on a PO receipt (which sets po_id). bin_id/warehouse_id carry the disposition. (mig 072)';
COMMENT ON COLUMN item_receipts.so_line_id IS
    'For a return receipt, the return SO line received against. NULL on a PO receipt. (mig 072)';
COMMENT ON COLUMN sales_order_lines.quantity_received IS
    'Denormalised received count for a return SO line (goods back against the <orig>-RMA). 0 on ordinary sale lines. Mirrors purchase_order_lines.quantity_received. (mig 072)';

COMMIT;
