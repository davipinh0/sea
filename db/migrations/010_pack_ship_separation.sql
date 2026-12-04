INSERT INTO app_settings (key, value) VALUES ('require_packing_before_shipping', 'true')
ON CONFLICT (key) DO NOTHING;

ALTER TABLE sales_orders ADD COLUMN IF NOT EXISTS carrier VARCHAR(100);
ALTER TABLE sales_orders ADD COLUMN IF NOT EXISTS tracking_number VARCHAR(255);

UPDATE users
SET allowed_functions = array_remove(allowed_functions, 'pack_ship') || ARRAY['pack', 'ship']
WHERE 'pack_ship' = ANY(allowed_functions);
