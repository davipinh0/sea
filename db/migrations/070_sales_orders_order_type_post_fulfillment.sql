SET lock_timeout = '5s';
SET statement_timeout = '60s';

BEGIN;

DO $$
BEGIN
    IF EXISTS (
        SELECT 1 FROM pg_constraint WHERE conname = 'sales_orders_order_type_check'
    ) THEN
        ALTER TABLE sales_orders DROP CONSTRAINT sales_orders_order_type_check;
    END IF;

    ALTER TABLE sales_orders
        ADD CONSTRAINT sales_orders_order_type_check
        CHECK (order_type IN (
            'sale','refund','backorder','replacement','exchange','return'
        ));
END $$;

COMMENT ON COLUMN sales_orders.order_type IS
    'Journey type. App-enforced via api/constants.py plus a DB CHECK. Values: sale (default), refund (credit-memo, mig 056), backorder (mig 067), and the post-fulfillment types (mig 070) replacement, exchange, return. Post-fulfillment children link to the original via parent_so_id and carry a readable so_number suffix (-REPLACEMENT / -EXCHANGE / -RMA / -REFUND).';

COMMIT;
