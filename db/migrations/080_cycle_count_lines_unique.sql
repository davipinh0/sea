SET lock_timeout = '5s';
SET statement_timeout = '120s';

BEGIN;

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint WHERE conname = 'uq_cycle_count_lines_count_item'
    ) THEN
        ALTER TABLE cycle_count_lines
            ADD CONSTRAINT uq_cycle_count_lines_count_item UNIQUE (count_id, item_id);
    END IF;
END $$;

COMMIT;
