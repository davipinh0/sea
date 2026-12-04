SET lock_timeout = '5s';
SET statement_timeout = '60s';

BEGIN;

ALTER TABLE preferred_bins
    DROP CONSTRAINT IF EXISTS preferred_bins_item_priority_key;

ALTER TABLE preferred_bins
    ADD CONSTRAINT preferred_bins_item_priority_key
        UNIQUE (item_id, priority) DEFERRABLE INITIALLY DEFERRED;

DROP INDEX IF EXISTS ix_preferred_bins_item_priority;

COMMIT;
