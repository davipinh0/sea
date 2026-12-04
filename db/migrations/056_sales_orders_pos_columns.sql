SET lock_timeout = '5s';
SET statement_timeout = '60s';

BEGIN;

ALTER TABLE sales_orders
    ADD COLUMN IF NOT EXISTS order_source          VARCHAR(20)  NOT NULL DEFAULT 'web',
    ADD COLUMN IF NOT EXISTS external_txn_ref      VARCHAR(128),
    ADD COLUMN IF NOT EXISTS idempotency_key       VARCHAR(64),
    ADD COLUMN IF NOT EXISTS idempotency_body_hash CHAR(64),
    ADD COLUMN IF NOT EXISTS cached_response_body  JSONB,
    ADD COLUMN IF NOT EXISTS order_type            VARCHAR(20)  NOT NULL DEFAULT 'sale',
    ADD COLUMN IF NOT EXISTS parent_so_id          INT,
    ADD COLUMN IF NOT EXISTS refunded_at           TIMESTAMPTZ,
    ADD COLUMN IF NOT EXISTS refund_so_id          INT;

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint WHERE conname = 'sales_orders_idempotency_key_uniq'
    ) THEN
        ALTER TABLE sales_orders
            ADD CONSTRAINT sales_orders_idempotency_key_uniq UNIQUE (idempotency_key);
    END IF;

    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint WHERE conname = 'sales_orders_order_type_check'
    ) THEN
        ALTER TABLE sales_orders
            ADD CONSTRAINT sales_orders_order_type_check CHECK (order_type IN ('sale','refund'));
    END IF;

    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint WHERE conname = 'sales_orders_parent_so_id_fkey'
    ) THEN
        ALTER TABLE sales_orders
            ADD CONSTRAINT sales_orders_parent_so_id_fkey
            FOREIGN KEY (parent_so_id) REFERENCES sales_orders(so_id);
    END IF;

    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint WHERE conname = 'sales_orders_refund_so_id_fkey'
    ) THEN
        ALTER TABLE sales_orders
            ADD CONSTRAINT sales_orders_refund_so_id_fkey
            FOREIGN KEY (refund_so_id) REFERENCES sales_orders(so_id);
    END IF;
END $$;

CREATE INDEX IF NOT EXISTS idx_so_idempotency
    ON sales_orders (idempotency_key)
    WHERE idempotency_key IS NOT NULL;

CREATE INDEX IF NOT EXISTS idx_so_external_txn
    ON sales_orders (external_txn_ref)
    WHERE external_txn_ref IS NOT NULL;

CREATE INDEX IF NOT EXISTS idx_so_parent
    ON sales_orders (parent_so_id)
    WHERE parent_so_id IS NOT NULL;

COMMIT;
