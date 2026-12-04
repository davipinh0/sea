ALTER TABLE sea_sessions ADD COLUMN IF NOT EXISTS channel VARCHAR(10)
    CHECK (channel IS NULL OR channel IN ('cookie', 'header'));
