BEGIN;

CREATE TABLE IF NOT EXISTS inbound_purchase_orders (
    inbound_id            BIGSERIAL    PRIMARY KEY,
    source_system         VARCHAR(64)  NOT NULL REFERENCES inbound_source_systems_allowlist(source_system),
    external_id           VARCHAR(128) NOT NULL,
    external_version      VARCHAR(64)  NOT NULL,
    canonical_id          UUID         NOT NULL,
    canonical_payload     JSONB        NOT NULL,
    source_payload        JSONB        NOT NULL,
    received_at           TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    status                VARCHAR(16)  NOT NULL DEFAULT 'applied',
    superseded_at         TIMESTAMPTZ,
    ingested_via_token_id BIGINT       NOT NULL REFERENCES wms_tokens(token_id) ON DELETE RESTRICT,
    CHECK (status IN ('applied','superseded'))
);

CREATE UNIQUE INDEX IF NOT EXISTS inbound_purchase_orders_idempotency
    ON inbound_purchase_orders (source_system, external_id, external_version);

CREATE INDEX IF NOT EXISTS inbound_purchase_orders_current
    ON inbound_purchase_orders (source_system, external_id, received_at DESC)
    WHERE status = 'applied';

CREATE INDEX IF NOT EXISTS inbound_purchase_orders_canonical
    ON inbound_purchase_orders (canonical_id);

ALTER TABLE purchase_orders
    ADD COLUMN IF NOT EXISTS latest_inbound_id BIGINT;

COMMIT;
