ALTER TABLE users ADD COLUMN IF NOT EXISTS warehouse_ids INT[] DEFAULT '{}';

UPDATE users SET warehouse_ids = ARRAY[warehouse_id]
WHERE warehouse_id IS NOT NULL AND (warehouse_ids IS NULL OR warehouse_ids = '{}');

UPDATE users SET role = 'USER' WHERE role NOT IN ('ADMIN', 'USER');

UPDATE users SET allowed_functions = '{receive,putaway,pick,pack,ship,count,transfer}'
WHERE allowed_functions IS NULL OR allowed_functions = '{}';
