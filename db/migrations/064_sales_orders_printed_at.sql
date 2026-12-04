ALTER TABLE sales_orders ADD COLUMN IF NOT EXISTS printed_at TIMESTAMPTZ;

CREATE INDEX IF NOT EXISTS ix_sales_orders_unprinted
    ON sales_orders (status, ship_by_date)
    WHERE printed_at IS NULL;
