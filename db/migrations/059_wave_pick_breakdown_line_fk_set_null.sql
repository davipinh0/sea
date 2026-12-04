SET lock_timeout = '5s';
SET statement_timeout = '60s';

BEGIN;

ALTER TABLE wave_pick_breakdown
    ALTER COLUMN so_line_id DROP NOT NULL;

ALTER TABLE wave_pick_breakdown
    DROP CONSTRAINT IF EXISTS wave_pick_breakdown_so_line_id_fkey,
    ADD CONSTRAINT wave_pick_breakdown_so_line_id_fkey
        FOREIGN KEY (so_line_id) REFERENCES sales_order_lines(so_line_id)
        ON DELETE SET NULL;

COMMIT;
