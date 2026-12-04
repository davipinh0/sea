SET lock_timeout = '5s';
SET statement_timeout = '60s';

BEGIN;

ALTER TABLE item_fulfillments
    ADD COLUMN IF NOT EXISTS pre_ship_status VARCHAR(20),
    ADD COLUMN IF NOT EXISTS voided_at       TIMESTAMPTZ,
    ADD COLUMN IF NOT EXISTS voided_by       VARCHAR(100),
    ADD COLUMN IF NOT EXISTS void_reason     VARCHAR(500),
    ADD COLUMN IF NOT EXISTS shipping_cost   NUMERIC(12,2);

UPDATE item_fulfillments
   SET pre_ship_status = 'PICKED'
 WHERE status = 'SHIPPED'
   AND pre_ship_status IS NULL;

CREATE TABLE IF NOT EXISTS dockd_idempotency (
    token_id            BIGINT       NOT NULL REFERENCES wms_tokens(token_id) ON DELETE CASCADE,
    idempotency_key     VARCHAR(64)  NOT NULL,
    endpoint            VARCHAR(50)  NOT NULL,
    so_number           VARCHAR(128) NOT NULL,
    request_body_sha256 CHAR(64)     NOT NULL,
    response_body       JSONB,
    response_status     SMALLINT,
    created_at          TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    PRIMARY KEY (token_id, idempotency_key)
);

CREATE INDEX IF NOT EXISTS dockd_idempotency_prune ON dockd_idempotency(created_at);

COMMIT;
