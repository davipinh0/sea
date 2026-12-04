CREATE OR REPLACE FUNCTION wms_tokens_revocation_notify()
RETURNS TRIGGER LANGUAGE plpgsql AS $$
BEGIN

    IF NEW.revoked_at IS NOT NULL
       AND (OLD.revoked_at IS NULL OR OLD.revoked_at <> NEW.revoked_at)
    THEN

        IF NEW.status IS DISTINCT FROM 'revoked' THEN
            UPDATE wms_tokens
               SET status = 'revoked'
             WHERE token_id = NEW.token_id;
        END IF;
        PERFORM pg_notify(
            'wms_token_revocations',
            NEW.token_id::text
        );
    END IF;
    RETURN NULL;
END;
$$;

DROP TRIGGER IF EXISTS tr_wms_tokens_revocation_notify ON wms_tokens;
CREATE TRIGGER tr_wms_tokens_revocation_notify
    AFTER UPDATE OF revoked_at ON wms_tokens
    FOR EACH ROW
    EXECUTE FUNCTION wms_tokens_revocation_notify();
