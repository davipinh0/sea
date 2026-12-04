BEGIN;

CREATE TABLE IF NOT EXISTS webhook_deliveries (
    delivery_id          BIGSERIAL    PRIMARY KEY,
    subscription_id      UUID         NOT NULL REFERENCES webhook_subscriptions(subscription_id) ON DELETE RESTRICT,
    event_id             BIGINT       NOT NULL,
    attempt_number       SMALLINT     NOT NULL,
    status               VARCHAR(16)  NOT NULL,
    scheduled_at         TIMESTAMPTZ  NOT NULL,
    attempted_at         TIMESTAMPTZ,
    completed_at         TIMESTAMPTZ,
    http_status          SMALLINT,
    response_body_hash   CHAR(64),
    response_time_ms     INTEGER,
    error_kind           VARCHAR(32),
    error_detail         VARCHAR(512),
    secret_generation    SMALLINT     NOT NULL,
    CONSTRAINT webhook_deliveries_attempt_number_range
        CHECK (attempt_number BETWEEN 1 AND 8),
    CONSTRAINT webhook_deliveries_status_enum
        CHECK (status IN ('pending', 'in_flight', 'succeeded', 'failed', 'dlq'))
);

CREATE INDEX IF NOT EXISTS webhook_deliveries_dispatch
    ON webhook_deliveries (subscription_id, scheduled_at)
    WHERE status = 'pending';

CREATE INDEX IF NOT EXISTS webhook_deliveries_latest
    ON webhook_deliveries (subscription_id, event_id, delivery_id DESC);

CREATE INDEX IF NOT EXISTS webhook_deliveries_dlq
    ON webhook_deliveries (subscription_id, completed_at)
    WHERE status = 'dlq';

CREATE INDEX IF NOT EXISTS webhook_deliveries_pending_count
    ON webhook_deliveries (subscription_id)
    WHERE status IN ('pending', 'in_flight');

COMMIT;
