SET lock_timeout = '5s';
SET statement_timeout = '60s';

BEGIN;

CREATE TABLE IF NOT EXISTS user_dashboard_preferences (
    user_id          INT PRIMARY KEY REFERENCES users(user_id) ON DELETE CASCADE,
    chart_order      JSONB NOT NULL DEFAULT '["picking","packing","shipped","received_skus","putaway_skus"]'::jsonb,
    default_range    VARCHAR(16) NOT NULL DEFAULT 'today'
                       CHECK (default_range IN ('today','yesterday','last_7d','last_30d','custom')),
    default_view     VARCHAR(8) NOT NULL DEFAULT 'charts'
                       CHECK (default_view IN ('charts','table')),
    updated_at       TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS ix_audit_log_dashboard
    ON audit_log(action_type, created_at, user_id, warehouse_id)
    INCLUDE (entity_id, details);

ALTER TABLE warehouses
    ADD COLUMN IF NOT EXISTS timezone VARCHAR(64) NOT NULL DEFAULT 'America/Denver';

COMMIT;
