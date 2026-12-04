SET lock_timeout = '5s';
SET statement_timeout = '60s';

BEGIN;

ALTER TABLE pick_tasks
    DROP CONSTRAINT pick_tasks_so_line_id_fkey,
    ADD CONSTRAINT pick_tasks_so_line_id_fkey
        FOREIGN KEY (so_line_id) REFERENCES sales_order_lines(so_line_id)
        ON DELETE SET NULL;

ALTER TABLE pick_tasks
    DROP CONSTRAINT pick_tasks_to_line_id_fkey,
    ADD CONSTRAINT pick_tasks_to_line_id_fkey
        FOREIGN KEY (to_line_id) REFERENCES transfer_order_lines(to_line_id)
        ON DELETE SET NULL;

COMMIT;
