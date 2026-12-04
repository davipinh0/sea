CREATE TABLE IF NOT EXISTS wms_tokens_audit (
    audit_id        BIGSERIAL    PRIMARY KEY,
    event_type      VARCHAR(16)  NOT NULL,
    rows_affected   INTEGER,
    sess_user       TEXT         NOT NULL,
    curr_user       TEXT         NOT NULL,
    backend_pid     INTEGER      NOT NULL,
    application_name TEXT,
    event_at        TIMESTAMPTZ  NOT NULL DEFAULT clock_timestamp()
);

CREATE INDEX IF NOT EXISTS wms_tokens_audit_event_at
    ON wms_tokens_audit (event_at DESC);

CREATE OR REPLACE FUNCTION wms_tokens_audit_delete()
RETURNS TRIGGER LANGUAGE plpgsql AS $$
DECLARE
    _count INTEGER;
BEGIN
    SELECT COUNT(*) INTO _count FROM deleted_rows;
    INSERT INTO wms_tokens_audit (
        event_type, rows_affected, sess_user, curr_user,
        backend_pid, application_name
    ) VALUES (
        'DELETE', _count, SESSION_USER, CURRENT_USER,
        pg_backend_pid(), current_setting('application_name', true)
    );
    RETURN NULL;
END;
$$;

DROP TRIGGER IF EXISTS tr_wms_tokens_audit_delete ON wms_tokens;
CREATE TRIGGER tr_wms_tokens_audit_delete
    AFTER DELETE ON wms_tokens
    REFERENCING OLD TABLE AS deleted_rows
    FOR EACH STATEMENT EXECUTE FUNCTION wms_tokens_audit_delete();

CREATE OR REPLACE FUNCTION wms_tokens_audit_truncate()
RETURNS TRIGGER LANGUAGE plpgsql AS $$
BEGIN
    INSERT INTO wms_tokens_audit (
        event_type, rows_affected, sess_user, curr_user,
        backend_pid, application_name
    ) VALUES (
        'TRUNCATE', NULL, SESSION_USER, CURRENT_USER,
        pg_backend_pid(), current_setting('application_name', true)
    );
    RETURN NULL;
END;
$$;

DROP TRIGGER IF EXISTS tr_wms_tokens_audit_truncate ON wms_tokens;
CREATE TRIGGER tr_wms_tokens_audit_truncate
    AFTER TRUNCATE ON wms_tokens
    FOR EACH STATEMENT EXECUTE FUNCTION wms_tokens_audit_truncate();
