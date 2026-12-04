COMMENT ON COLUMN sales_orders.status IS
    'Lifecycle: OPEN, PICKED, PACKED, SHIPPED, CANCELLED, REFUNDED, FRAUD_REVIEW, WAITING_STOCK. Enforced by api/constants.py, not by a DB CHECK. WAITING_STOCK (mig 067) is a backorder-only off-ramp; a BO flips to OPEN once any inventory increase in its warehouse makes all of its lines satisfiable (mig 081). REFUNDED added in mig 074.';
