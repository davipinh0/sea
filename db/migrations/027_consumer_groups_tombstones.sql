CREATE TABLE IF NOT EXISTS consumer_groups_tombstones (
    consumer_group_id      VARCHAR(64)  PRIMARY KEY,
    last_cursor_at_delete  BIGINT       NOT NULL DEFAULT 0,
    connector_id           VARCHAR(64),
    deleted_at             TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    deleted_by             VARCHAR(100)
);
