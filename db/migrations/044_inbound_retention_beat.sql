BEGIN;

CREATE TABLE IF NOT EXISTS inbound_cleanup_runs (
    run_id              BIGSERIAL    PRIMARY KEY,
    resource            VARCHAR(32)  NOT NULL,
    started_at          TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    finished_at         TIMESTAMPTZ,
    rows_nullified      INTEGER      NOT NULL DEFAULT 0,
    retention_days      INTEGER      NOT NULL,
    status              VARCHAR(16)  NOT NULL DEFAULT 'running',
    error_message       TEXT,
    CHECK (resource IN ('sales_orders','items','customers','vendors','purchase_orders')),
    CHECK (status   IN ('running','succeeded','failed'))
);

CREATE INDEX IF NOT EXISTS inbound_cleanup_runs_resource_started
    ON inbound_cleanup_runs (resource, started_at DESC);

CREATE INDEX IF NOT EXISTS inbound_cleanup_runs_status_started
    ON inbound_cleanup_runs (status, started_at DESC)
    WHERE status = 'failed';

COMMIT;
