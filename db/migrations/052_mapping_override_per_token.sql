SET lock_timeout = '5s';
SET statement_timeout = '60s';

BEGIN;

ALTER TABLE wms_tokens
    ADD COLUMN IF NOT EXISTS mapping_overrides JSONB NOT NULL DEFAULT '{}'::jsonb;

COMMIT;
