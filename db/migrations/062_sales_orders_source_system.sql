ALTER TABLE sales_orders
    ADD COLUMN IF NOT EXISTS source_system VARCHAR(64)
        REFERENCES inbound_source_systems_allowlist(source_system);

UPDATE sales_orders so
   SET source_system = sub.source_system
  FROM (
      SELECT iso.source_system, sales.so_id
        FROM sales_orders sales
        JOIN inbound_sales_orders iso
          ON iso.inbound_id = sales.latest_inbound_id
       WHERE sales.latest_inbound_id IS NOT NULL
         AND iso.status = 'applied'
  ) sub
 WHERE so.so_id = sub.so_id
   AND so.source_system IS NULL;

CREATE INDEX IF NOT EXISTS ix_sales_orders_source_system
    ON sales_orders (source_system)
    WHERE source_system IS NOT NULL;
