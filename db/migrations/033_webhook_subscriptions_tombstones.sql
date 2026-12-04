BEGIN;

CREATE TABLE IF NOT EXISTS webhook_subscriptions_tombstones (
    tombstone_id            BIGSERIAL    PRIMARY KEY,
    subscription_id         UUID         NOT NULL,
    delivery_url_at_delete  TEXT         NOT NULL,
    connector_id            VARCHAR(64)  NOT NULL,
    deleted_at              TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    deleted_by              INTEGER      NOT NULL REFERENCES users(user_id),
    acknowledged_at         TIMESTAMPTZ,
    acknowledged_by         INTEGER      REFERENCES users(user_id)
);

CREATE INDEX IF NOT EXISTS webhook_subscriptions_tombstones_url_unack
    ON webhook_subscriptions_tombstones (delivery_url_at_delete)
    WHERE acknowledged_at IS NULL;

COMMIT;
