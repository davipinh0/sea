CREATE TABLE IF NOT EXISTS wms_tokens (
    token_id       BIGSERIAL     PRIMARY KEY,
    token_name     VARCHAR(128)  NOT NULL,
    token_hash     CHAR(64)      UNIQUE NOT NULL,
    warehouse_ids  BIGINT[]      NOT NULL DEFAULT '{}',
    event_types    TEXT[]        NOT NULL DEFAULT '{}',
    endpoints      TEXT[]        NOT NULL DEFAULT '{}',
    connector_id   VARCHAR(64)   REFERENCES connectors(connector_id),
    status         VARCHAR(16)   NOT NULL DEFAULT 'active',
    created_at     TIMESTAMPTZ   NOT NULL DEFAULT NOW(),
    rotated_at     TIMESTAMPTZ   NOT NULL DEFAULT NOW(),
    expires_at     TIMESTAMPTZ   NOT NULL DEFAULT (NOW() + INTERVAL '1 year'),
    revoked_at     TIMESTAMPTZ,
    last_used_at   TIMESTAMPTZ
);

CREATE INDEX IF NOT EXISTS wms_tokens_status_rotated
    ON wms_tokens (status, rotated_at);
