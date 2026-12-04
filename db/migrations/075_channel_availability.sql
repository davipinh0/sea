SET lock_timeout = '5s';
SET statement_timeout = '60s';

BEGIN;

CREATE SEQUENCE IF NOT EXISTS channel_availability_version_seq AS BIGINT;

CREATE TABLE IF NOT EXISTS channels (
    channel_id            VARCHAR(64)  PRIMARY KEY,
    display_name          VARCHAR(128) NOT NULL,
    delivery_url          TEXT         NOT NULL,

    sku_scope             JSONB        NOT NULL DEFAULT '{}'::jsonb,

    transform             JSONB        NOT NULL DEFAULT '{}'::jsonb,
    status                VARCHAR(16)  NOT NULL DEFAULT 'active',
    pause_reason          VARCHAR(32),
    rate_limit_per_second INTEGER      NOT NULL DEFAULT 10,
    batch_size            INTEGER      NOT NULL DEFAULT 100,
    debounce_seconds      INTEGER      NOT NULL DEFAULT 30,
    pending_ceiling       INTEGER      NOT NULL DEFAULT 100000,
    dlq_ceiling           INTEGER      NOT NULL DEFAULT 1000,
    last_published_at     TIMESTAMPTZ,
    created_at            TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    created_by            VARCHAR(100) NOT NULL,
    updated_at            TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    external_id           UUID         UNIQUE NOT NULL,
    CONSTRAINT channels_delivery_url_scheme
        CHECK (delivery_url ~ '^https?://'),
    CONSTRAINT channels_rate_limit_range
        CHECK (rate_limit_per_second BETWEEN 1 AND 1000),
    CONSTRAINT channels_batch_size_range
        CHECK (batch_size BETWEEN 1 AND 1000),
    CONSTRAINT channels_debounce_range
        CHECK (debounce_seconds BETWEEN 0 AND 3600),
    CONSTRAINT channels_pending_ceiling_range
        CHECK (pending_ceiling BETWEEN 100 AND 1000000),
    CONSTRAINT channels_dlq_ceiling_range
        CHECK (dlq_ceiling BETWEEN 10 AND 100000),

    CONSTRAINT channels_status_enum
        CHECK (status IN ('active', 'paused', 'revoked')),
    CONSTRAINT channels_pause_reason_enum
        CHECK (
            pause_reason IS NULL
            OR pause_reason IN (
                'manual',
                'pending_ceiling',
                'dlq_ceiling',
                'malformed_config'
            )
        )
);

CREATE INDEX IF NOT EXISTS ix_channels_active
    ON channels (status)
    WHERE status = 'active';

CREATE TABLE IF NOT EXISTS channel_availability (
    channel_id        VARCHAR(64)  NOT NULL REFERENCES channels(channel_id) ON DELETE CASCADE,
    item_id           INT          NOT NULL REFERENCES items(item_id),
    available_qty     INTEGER      NOT NULL DEFAULT 0,
    current_version   BIGINT       NOT NULL DEFAULT 0,
    last_version      BIGINT       NOT NULL DEFAULT 0,
    attempt_count     INTEGER      NOT NULL DEFAULT 0,
    next_attempt_at   TIMESTAMPTZ,
    dlq               BOOLEAN      NOT NULL DEFAULT FALSE,
    last_error        TEXT,
    last_published_at TIMESTAMPTZ,
    updated_at        TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    PRIMARY KEY (channel_id, item_id)
);

CREATE INDEX IF NOT EXISTS ix_channel_availability_dirty
    ON channel_availability (channel_id, current_version)
    WHERE current_version > last_version;

CREATE INDEX IF NOT EXISTS ix_channel_availability_dlq
    ON channel_availability (channel_id)
    WHERE dlq = TRUE;

CREATE TABLE IF NOT EXISTS channel_recompute_state (
    only_row     BOOLEAN     PRIMARY KEY DEFAULT TRUE,
    last_cursor  BIGINT      NOT NULL DEFAULT 0,
    updated_at   TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT channel_recompute_state_singleton CHECK (only_row = TRUE)
);

INSERT INTO channel_recompute_state (only_row, last_cursor)
VALUES (TRUE, 0)
ON CONFLICT (only_row) DO NOTHING;

COMMENT ON TABLE channels IS
    'Pipe C per-channel availability config. Standalone (not linked to the v1.3 connectors stub): a channel owns its delivery_url HTTP sink, SKU scope, declarative transform map, and rate/batch/debounce knobs. status lifecycle mirrors webhook_subscriptions (active/paused/revoked).';

COMMENT ON COLUMN channels.sku_scope IS
    'Which items publish on this channel. {"skus": [...], "categories": [...], "warehouse_ids": [...]}. An absent or empty dimension imposes no restriction on that dimension; {} publishes every active item across every warehouse.';

COMMENT ON COLUMN channels.transform IS
    'Declarative outbound payload transform. {"rename": {"sku": "seller_sku"}, "constants": {"fulfillment_channel": "AMAZON_NA"}}. Field rename + constant injection only -- no expression evaluation (deferred). Covers the Amazon FBA vs MFN distinction.';

COMMENT ON COLUMN channels.debounce_seconds IS
    'Minimum seconds between consecutive publishes for this channel. The publisher collapses all dirty rows accumulated during the window into one batch on the next tick. 0 disables debounce (publish on every wake).';

COMMENT ON TABLE channel_availability IS
    'Materialized sellable availability per (channel, item). available_qty = SUM(on_hand - allocated) over the channel''s in-scope warehouses, Pickable/PickableStaging bins only. A row is dirty (awaiting publish) iff current_version > last_version; the publisher advances last_version to the value it published.';

COMMENT ON COLUMN channel_availability.current_version IS
    'nextval(channel_availability_version_seq) stamped each time the recompute service observes available_qty actually change. A no-op recompute does not bump it, so an inventory event that nets to the same sellable number enqueues no publish.';

COMMENT ON COLUMN channel_availability.dlq IS
    'TRUE once attempt_count exhausts the retry schedule. A parked row is skipped by the claim until a NEWER current_version arrives (a fresh inventory change), which resets dlq/attempt_count/next_attempt_at so current state always gets another chance.';

COMMIT;
