ALTER TABLE sync_state
    ADD COLUMN IF NOT EXISTS running_since TIMESTAMPTZ;

UPDATE sync_state SET running_since = NOW()
    WHERE sync_status = 'running' AND running_since IS NULL;
