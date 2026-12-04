CREATE TABLE IF NOT EXISTS connectors (
    connector_id VARCHAR(64) PRIMARY KEY,
    display_name VARCHAR(128) NOT NULL,
    created_at   TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    updated_at   TIMESTAMPTZ  NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS consumer_groups (
    consumer_group_id VARCHAR(64)  PRIMARY KEY,
    connector_id      VARCHAR(64)  NOT NULL REFERENCES connectors(connector_id),
    last_cursor       BIGINT       NOT NULL DEFAULT 0,
    last_heartbeat    TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    subscription      JSONB        NOT NULL DEFAULT '{}'::jsonb,
    created_at        TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    updated_at        TIMESTAMPTZ  NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS ix_consumer_groups_connector
    ON consumer_groups (connector_id);
