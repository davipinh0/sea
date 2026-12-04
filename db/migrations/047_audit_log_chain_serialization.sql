BEGIN;

CREATE TABLE IF NOT EXISTS audit_log_chain_head (
    singleton  BOOLEAN PRIMARY KEY DEFAULT TRUE CHECK (singleton),
    row_hash   BYTEA NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

INSERT INTO audit_log_chain_head (singleton, row_hash)
SELECT TRUE, COALESCE(
    (SELECT row_hash FROM audit_log ORDER BY log_id DESC LIMIT 1),
    '\x00'::bytea
)
ON CONFLICT (singleton) DO UPDATE
   SET row_hash = COALESCE(
        (SELECT row_hash FROM audit_log ORDER BY log_id DESC LIMIT 1),
        '\x00'::bytea
   );

ALTER TABLE audit_log ALTER COLUMN log_id DROP DEFAULT;

CREATE OR REPLACE FUNCTION audit_log_chain_hash() RETURNS TRIGGER AS $$
DECLARE
    prev BYTEA;
    payload TEXT;
BEGIN

    LOCK TABLE audit_log_chain_head IN EXCLUSIVE MODE;
    NEW.log_id := nextval('audit_log_log_id_seq');
    SELECT row_hash INTO prev FROM audit_log_chain_head
     WHERE singleton = TRUE;
    NEW.prev_hash := COALESCE(prev, '\x00'::bytea);
    payload := COALESCE(NEW.action_type, '') || '|' ||
               COALESCE(NEW.entity_type, '') || '|' ||
               COALESCE(NEW.entity_id::text, '') || '|' ||
               COALESCE(NEW.user_id, '') || '|' ||
               COALESCE(NEW.warehouse_id::text, '') || '|' ||
               COALESCE(NEW.details::text, '') || '|' ||
               COALESCE(NEW.created_at::text, NOW()::text);
    NEW.row_hash := digest(NEW.prev_hash || payload::bytea, 'sha256');
    UPDATE audit_log_chain_head
       SET row_hash = NEW.row_hash, updated_at = NOW()
     WHERE singleton = TRUE;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

COMMIT;
