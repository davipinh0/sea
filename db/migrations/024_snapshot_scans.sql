CREATE TABLE IF NOT EXISTS snapshot_scans (
    scan_id              UUID          PRIMARY KEY,
    pg_snapshot_id       TEXT,
    snapshot_event_id    BIGINT,
    warehouse_id         INTEGER       NOT NULL,
    started_at           TIMESTAMPTZ   NOT NULL DEFAULT NOW(),
    last_accessed_at     TIMESTAMPTZ   NOT NULL DEFAULT NOW(),
    status               VARCHAR(16)   NOT NULL DEFAULT 'pending',
    created_by_token_id  BIGINT        REFERENCES wms_tokens(token_id)
);

CREATE INDEX IF NOT EXISTS snapshot_scans_status_started
    ON snapshot_scans (status, started_at);

CREATE OR REPLACE FUNCTION notify_snapshot_scans_pending()
RETURNS TRIGGER LANGUAGE plpgsql AS $$
BEGIN
    IF NEW.status = 'pending' THEN
        PERFORM pg_notify('snapshot_scans_pending', NEW.scan_id::text);
    END IF;
    RETURN NEW;
END $$;

DROP TRIGGER IF EXISTS tr_snapshot_scans_notify ON snapshot_scans;
CREATE TRIGGER tr_snapshot_scans_notify
    AFTER INSERT ON snapshot_scans
    FOR EACH ROW EXECUTE FUNCTION notify_snapshot_scans_pending();
