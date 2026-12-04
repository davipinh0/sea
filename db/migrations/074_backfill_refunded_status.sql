SET lock_timeout = '5s';
SET statement_timeout = '60s';

BEGIN;

UPDATE sales_orders
   SET status = 'REFUNDED'
 WHERE status = 'CANCELLED'
   AND (
        refunded_at IS NOT NULL
     OR refund_so_id IS NOT NULL
     OR cancellation_reason = 'refunded'
   );

COMMIT;
