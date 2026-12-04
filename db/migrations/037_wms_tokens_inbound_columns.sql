BEGIN;

CREATE TABLE IF NOT EXISTS inbound_source_systems_allowlist (
    source_system  VARCHAR(64)  PRIMARY KEY,
    kind           VARCHAR(16)  NOT NULL CHECK (kind IN ('connector','internal_tool','manual_import')),
    notes          TEXT,
    created_at     TIMESTAMPTZ  NOT NULL DEFAULT NOW()
);

ALTER TABLE wms_tokens
    ADD COLUMN IF NOT EXISTS source_system     VARCHAR(64) REFERENCES inbound_source_systems_allowlist(source_system),
    ADD COLUMN IF NOT EXISTS inbound_resources TEXT[]      NOT NULL DEFAULT '{}',
    ADD COLUMN IF NOT EXISTS mapping_override  BOOLEAN     NOT NULL DEFAULT FALSE;

CREATE TABLE IF NOT EXISTS inbound_source_systems_allowlist_audit (
    audit_id         BIGSERIAL    PRIMARY KEY,
    event_type       VARCHAR(16)  NOT NULL,
    rows_affected    INTEGER,
    sess_user        TEXT         NOT NULL,
    curr_user        TEXT         NOT NULL,
    backend_pid      INTEGER      NOT NULL,
    application_name TEXT,
    event_at         TIMESTAMPTZ  NOT NULL DEFAULT clock_timestamp()
);

CREATE INDEX IF NOT EXISTS inbound_source_systems_allowlist_audit_event_at
    ON inbound_source_systems_allowlist_audit (event_at DESC);

CREATE OR REPLACE FUNCTION inbound_source_systems_allowlist_audit_delete()
RETURNS TRIGGER LANGUAGE plpgsql AS $$
DECLARE
    _count INTEGER;
BEGIN
    SELECT COUNT(*) INTO _count FROM deleted_rows;
    INSERT INTO inbound_source_systems_allowlist_audit (
        event_type, rows_affected, sess_user, curr_user,
        backend_pid, application_name
    ) VALUES (
        'DELETE', _count, SESSION_USER, CURRENT_USER,
        pg_backend_pid(), current_setting('application_name', true)
    );
    RETURN NULL;
END;
$$;

DROP TRIGGER IF EXISTS tr_inbound_source_systems_allowlist_audit_delete
    ON inbound_source_systems_allowlist;
CREATE TRIGGER tr_inbound_source_systems_allowlist_audit_delete
    AFTER DELETE ON inbound_source_systems_allowlist
    REFERENCING OLD TABLE AS deleted_rows
    FOR EACH STATEMENT EXECUTE FUNCTION inbound_source_systems_allowlist_audit_delete();

CREATE OR REPLACE FUNCTION inbound_source_systems_allowlist_audit_truncate()
RETURNS TRIGGER LANGUAGE plpgsql AS $$
BEGIN
    INSERT INTO inbound_source_systems_allowlist_audit (
        event_type, rows_affected, sess_user, curr_user,
        backend_pid, application_name
    ) VALUES (
        'TRUNCATE', NULL, SESSION_USER, CURRENT_USER,
        pg_backend_pid(), current_setting('application_name', true)
    );
    RETURN NULL;
END;
$$;

DROP TRIGGER IF EXISTS tr_inbound_source_systems_allowlist_audit_truncate
    ON inbound_source_systems_allowlist;
CREATE TRIGGER tr_inbound_source_systems_allowlist_audit_truncate
    AFTER TRUNCATE ON inbound_source_systems_allowlist
    FOR EACH STATEMENT EXECUTE FUNCTION inbound_source_systems_allowlist_audit_truncate();

COMMIT;
