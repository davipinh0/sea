ALTER TABLE users ADD COLUMN IF NOT EXISTS auth_source VARCHAR(10) NOT NULL DEFAULT 'LOCAL';
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'ck_users_auth_source') THEN
        ALTER TABLE users ADD CONSTRAINT ck_users_auth_source
            CHECK (auth_source IN ('LOCAL', 'AD'));
    END IF;
END $$;
