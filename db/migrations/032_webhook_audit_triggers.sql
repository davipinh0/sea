BEGIN;

CREATE TABLE IF NOT EXISTS webhook_subscriptions_audit (
    audit_id          BIGSERIAL    PRIMARY KEY,
    event_type        VARCHAR(16)  NOT NULL,
    rows_affected     INTEGER,
    sess_user         TEXT         NOT NULL,
    curr_user         TEXT         NOT NULL,
    backend_pid       INTEGER      NOT NULL,
    application_name  TEXT,
    event_at          TIMESTAMPTZ  NOT NULL DEFAULT clock_timestamp()
);

CREATE INDEX IF NOT EXISTS webhook_subscriptions_audit_event_at
    ON webhook_subscriptions_audit (event_at DESC);

CREATE OR REPLACE FUNCTION webhook_subscriptions_audit_delete()
RETURNS TRIGGER LANGUAGE plpgsql AS $$
DECLARE
    _count INTEGER;
BEGIN
    SELECT COUNT(*) INTO _count FROM deleted_rows;
    INSERT INTO webhook_subscriptions_audit (
        event_type, rows_affected, sess_user, curr_user,
        backend_pid, application_name
    ) VALUES (
        'DELETE', _count, SESSION_USER, CURRENT_USER,
        pg_backend_pid(), current_setting('application_name', true)
    );
    RETURN NULL;
END;
$$;

DROP TRIGGER IF EXISTS tr_webhook_subscriptions_audit_delete ON webhook_subscriptions;
CREATE TRIGGER tr_webhook_subscriptions_audit_delete
    AFTER DELETE ON webhook_subscriptions
    REFERENCING OLD TABLE AS deleted_rows
    FOR EACH STATEMENT EXECUTE FUNCTION webhook_subscriptions_audit_delete();

CREATE OR REPLACE FUNCTION webhook_subscriptions_audit_truncate()
RETURNS TRIGGER LANGUAGE plpgsql AS $$
BEGIN
    INSERT INTO webhook_subscriptions_audit (
        event_type, rows_affected, sess_user, curr_user,
        backend_pid, application_name
    ) VALUES (
        'TRUNCATE', NULL, SESSION_USER, CURRENT_USER,
        pg_backend_pid(), current_setting('application_name', true)
    );
    RETURN NULL;
END;
$$;

DROP TRIGGER IF EXISTS tr_webhook_subscriptions_audit_truncate ON webhook_subscriptions;
CREATE TRIGGER tr_webhook_subscriptions_audit_truncate
    AFTER TRUNCATE ON webhook_subscriptions
    FOR EACH STATEMENT EXECUTE FUNCTION webhook_subscriptions_audit_truncate();

CREATE TABLE IF NOT EXISTS webhook_secrets_audit (
    audit_id          BIGSERIAL    PRIMARY KEY,
    event_type        VARCHAR(16)  NOT NULL,
    rows_affected     INTEGER,
    sess_user         TEXT         NOT NULL,
    curr_user         TEXT         NOT NULL,
    backend_pid       INTEGER      NOT NULL,
    application_name  TEXT,
    event_at          TIMESTAMPTZ  NOT NULL DEFAULT clock_timestamp()
);

CREATE INDEX IF NOT EXISTS webhook_secrets_audit_event_at
    ON webhook_secrets_audit (event_at DESC);

CREATE OR REPLACE FUNCTION webhook_secrets_audit_delete()
RETURNS TRIGGER LANGUAGE plpgsql AS $$
DECLARE
    _count INTEGER;
BEGIN
    SELECT COUNT(*) INTO _count FROM deleted_rows;
    INSERT INTO webhook_secrets_audit (
        event_type, rows_affected, sess_user, curr_user,
        backend_pid, application_name
    ) VALUES (
        'DELETE', _count, SESSION_USER, CURRENT_USER,
        pg_backend_pid(), current_setting('application_name', true)
    );
    RETURN NULL;
END;
$$;

DROP TRIGGER IF EXISTS tr_webhook_secrets_audit_delete ON webhook_secrets;
CREATE TRIGGER tr_webhook_secrets_audit_delete
    AFTER DELETE ON webhook_secrets
    REFERENCING OLD TABLE AS deleted_rows
    FOR EACH STATEMENT EXECUTE FUNCTION webhook_secrets_audit_delete();

CREATE OR REPLACE FUNCTION webhook_secrets_audit_truncate()
RETURNS TRIGGER LANGUAGE plpgsql AS $$
BEGIN
    INSERT INTO webhook_secrets_audit (
        event_type, rows_affected, sess_user, curr_user,
        backend_pid, application_name
    ) VALUES (
        'TRUNCATE', NULL, SESSION_USER, CURRENT_USER,
        pg_backend_pid(), current_setting('application_name', true)
    );
    RETURN NULL;
END;
$$;

DROP TRIGGER IF EXISTS tr_webhook_secrets_audit_truncate ON webhook_secrets;
CREATE TRIGGER tr_webhook_secrets_audit_truncate
    AFTER TRUNCATE ON webhook_secrets
    FOR EACH STATEMENT EXECUTE FUNCTION webhook_secrets_audit_truncate();

COMMIT;
