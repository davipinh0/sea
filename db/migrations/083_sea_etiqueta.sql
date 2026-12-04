ALTER TABLE purchase_orders
    ADD COLUMN IF NOT EXISTS reservation_number   VARCHAR(40),
    ADD COLUMN IF NOT EXISTS label_date           DATE,
    ADD COLUMN IF NOT EXISTS department           VARCHAR(60),
    ADD COLUMN IF NOT EXISTS pickup_location      VARCHAR(120),
    ADD COLUMN IF NOT EXISTS unload_location      VARCHAR(120),
    ADD COLUMN IF NOT EXISTS requester_name       VARCHAR(120),
    ADD COLUMN IF NOT EXISTS receiver_name        VARCHAR(120),
    ADD COLUMN IF NOT EXISTS service_order_number VARCHAR(40),

    ADD COLUMN IF NOT EXISTS data_source          VARCHAR(20)
        CHECK (data_source IS NULL OR data_source IN ('MANUAL', 'ETIQUETA', 'INTEGRACAO')),

    ADD COLUMN IF NOT EXISTS review_notes         TEXT;

CREATE INDEX IF NOT EXISTS ix_purchase_orders_reservation
    ON purchase_orders(reservation_number) WHERE reservation_number IS NOT NULL;

ALTER TABLE purchase_order_lines
    ADD COLUMN IF NOT EXISTS lot_number  VARCHAR(50),
    ADD COLUMN IF NOT EXISTS expiry_date DATE,
    ADD COLUMN IF NOT EXISTS uom         VARCHAR(10),
    ADD COLUMN IF NOT EXISTS created_at  TIMESTAMPTZ DEFAULT NOW();

ALTER TABLE items ADD COLUMN IF NOT EXISTS uom VARCHAR(10);
