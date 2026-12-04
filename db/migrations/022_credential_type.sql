ALTER TABLE connector_credentials
    ADD COLUMN IF NOT EXISTS credential_type VARCHAR(32) NOT NULL DEFAULT 'connector_api_key';
