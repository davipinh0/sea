ALTER TABLE items ADD COLUMN IF NOT EXISTS pack_weight_kg INT
    CHECK (pack_weight_kg IS NULL OR pack_weight_kg > 0);
