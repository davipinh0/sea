CREATE EXTENSION IF NOT EXISTS pgcrypto;

BEGIN;

ALTER TABLE users                 ADD COLUMN IF NOT EXISTS external_id UUID UNIQUE NOT NULL DEFAULT gen_random_uuid();
ALTER TABLE items                 ADD COLUMN IF NOT EXISTS external_id UUID UNIQUE NOT NULL DEFAULT gen_random_uuid();
ALTER TABLE bins                  ADD COLUMN IF NOT EXISTS external_id UUID UNIQUE NOT NULL DEFAULT gen_random_uuid();
ALTER TABLE sales_orders          ADD COLUMN IF NOT EXISTS external_id UUID UNIQUE NOT NULL DEFAULT gen_random_uuid();
ALTER TABLE purchase_orders       ADD COLUMN IF NOT EXISTS external_id UUID UNIQUE NOT NULL DEFAULT gen_random_uuid();
ALTER TABLE item_receipts         ADD COLUMN IF NOT EXISTS external_id UUID UNIQUE NOT NULL DEFAULT gen_random_uuid();
ALTER TABLE inventory_adjustments ADD COLUMN IF NOT EXISTS external_id UUID UNIQUE NOT NULL DEFAULT gen_random_uuid();
ALTER TABLE bin_transfers         ADD COLUMN IF NOT EXISTS external_id UUID UNIQUE NOT NULL DEFAULT gen_random_uuid();
ALTER TABLE cycle_counts          ADD COLUMN IF NOT EXISTS external_id UUID UNIQUE NOT NULL DEFAULT gen_random_uuid();
ALTER TABLE item_fulfillments     ADD COLUMN IF NOT EXISTS external_id UUID UNIQUE NOT NULL DEFAULT gen_random_uuid();

COMMIT;

CREATE TABLE IF NOT EXISTS integration_events (
    event_id              BIGSERIAL    PRIMARY KEY,
    event_type            VARCHAR(64)  NOT NULL,
    event_version         SMALLINT     NOT NULL DEFAULT 1,
    event_timestamp       TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    aggregate_type        VARCHAR(32)  NOT NULL,
    aggregate_id          BIGINT       NOT NULL,
    aggregate_external_id UUID         NOT NULL,
    warehouse_id          INT          NOT NULL REFERENCES warehouses(warehouse_id),
    source_txn_id         UUID         NOT NULL,
    visible_at            TIMESTAMPTZ,
    payload               JSONB        NOT NULL,
    CONSTRAINT integration_events_idempotency_key
        UNIQUE (aggregate_type, aggregate_id, event_type, source_txn_id)
);

CREATE INDEX IF NOT EXISTS ix_integration_events_warehouse_event
    ON integration_events (warehouse_id, event_id);
CREATE INDEX IF NOT EXISTS ix_integration_events_type_event
    ON integration_events (event_type, event_id);
CREATE INDEX IF NOT EXISTS ix_integration_events_visible_at
    ON integration_events (visible_at)
    WHERE visible_at IS NOT NULL;

CREATE OR REPLACE FUNCTION set_integration_event_visible_at()
RETURNS TRIGGER LANGUAGE plpgsql AS $$
BEGIN
    UPDATE integration_events
       SET visible_at = clock_timestamp()
     WHERE event_id = NEW.event_id;
    RETURN NULL;
END;
$$;

DROP TRIGGER IF EXISTS tr_integration_events_visible_at ON integration_events;
CREATE CONSTRAINT TRIGGER tr_integration_events_visible_at
    AFTER INSERT ON integration_events
    DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION set_integration_event_visible_at();
