ALTER TABLE sync_state
    ADD COLUMN IF NOT EXISTS run_id UUID;

UPDATE sync_state
    SET run_id = gen_random_uuid()
    WHERE sync_status = 'running' AND run_id IS NULL;
