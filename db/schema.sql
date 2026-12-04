CREATE EXTENSION IF NOT EXISTS pgcrypto;

CREATE TABLE warehouses (
    warehouse_id SERIAL PRIMARY KEY,
    warehouse_code VARCHAR(20) NOT NULL UNIQUE,
    warehouse_name VARCHAR(100) NOT NULL,
    address VARCHAR(500),
    is_active BOOLEAN DEFAULT TRUE,
    created_at TIMESTAMPTZ DEFAULT NOW(),

    timezone VARCHAR(64) NOT NULL DEFAULT 'America/Denver'
);

CREATE TABLE zones (
    zone_id SERIAL PRIMARY KEY,
    warehouse_id INT NOT NULL REFERENCES warehouses(warehouse_id),
    zone_code VARCHAR(20) NOT NULL,
    zone_name VARCHAR(100) NOT NULL,
    zone_type VARCHAR(50) NOT NULL,
    is_active BOOLEAN DEFAULT TRUE,
    UNIQUE(warehouse_id, zone_code)
);

CREATE TABLE bins (
    bin_id SERIAL PRIMARY KEY,
    zone_id INT NOT NULL REFERENCES zones(zone_id),
    warehouse_id INT NOT NULL REFERENCES warehouses(warehouse_id),
    bin_code VARCHAR(50) NOT NULL,
    bin_barcode VARCHAR(100) NOT NULL,
    bin_type VARCHAR(50) NOT NULL DEFAULT 'Pickable',
    aisle VARCHAR(10),
    row_num VARCHAR(10),
    level_num VARCHAR(10),
    position_num VARCHAR(10),
    pick_sequence INT NOT NULL DEFAULT 0,
    putaway_sequence INT NOT NULL DEFAULT 0,
    max_weight_lbs DECIMAL(10,2),
    max_volume_cuft DECIMAL(10,2),
    description VARCHAR(200),
    is_active BOOLEAN DEFAULT TRUE,
    external_id UUID UNIQUE NOT NULL,
    UNIQUE(warehouse_id, bin_code)
);

CREATE INDEX ix_bins_pick_sequence ON bins(warehouse_id, pick_sequence);
CREATE INDEX ix_bins_barcode ON bins(bin_barcode);

CREATE TABLE items (
    item_id SERIAL PRIMARY KEY,
    sku VARCHAR(50) NOT NULL UNIQUE,
    item_name VARCHAR(200) NOT NULL,
    description VARCHAR(1000),
    barcode_aliases JSONB,
    category VARCHAR(100),
    weight_lbs DECIMAL(10,4),
    length_in DECIMAL(10,2),
    width_in DECIMAL(10,2),
    height_in DECIMAL(10,2),
    default_bin_id INT REFERENCES bins(bin_id),
    reorder_point INT DEFAULT 0,
    reorder_qty INT DEFAULT 0,
    is_lot_tracked BOOLEAN DEFAULT FALSE,
    is_serial_tracked BOOLEAN DEFAULT FALSE,
    is_active BOOLEAN DEFAULT TRUE,
    created_at TIMESTAMPTZ DEFAULT NOW(),
    updated_at TIMESTAMPTZ DEFAULT NOW(),
    external_id UUID UNIQUE NOT NULL,

    latest_inbound_id BIGINT
);

CREATE INDEX ix_items_sku ON items(sku);

CREATE TABLE inventory (
    inventory_id SERIAL PRIMARY KEY,
    item_id INT NOT NULL REFERENCES items(item_id),
    bin_id INT NOT NULL REFERENCES bins(bin_id),
    warehouse_id INT NOT NULL REFERENCES warehouses(warehouse_id),
    quantity_on_hand INT NOT NULL DEFAULT 0,
    quantity_allocated INT NOT NULL DEFAULT 0,

    lot_number VARCHAR(50),
    expiry_date DATE,
    last_counted_at TIMESTAMPTZ,
    updated_at TIMESTAMPTZ DEFAULT NOW(),
    UNIQUE(item_id, bin_id, lot_number)
);

CREATE INDEX ix_inventory_item ON inventory(item_id);
CREATE INDEX ix_inventory_bin ON inventory(bin_id);
CREATE INDEX ix_inventory_warehouse ON inventory(warehouse_id);

CREATE TABLE purchase_orders (
    po_id SERIAL PRIMARY KEY,
    po_number VARCHAR(50) NOT NULL UNIQUE,
    po_barcode VARCHAR(100),
    vendor_name VARCHAR(200),
    vendor_id VARCHAR(50),
    status VARCHAR(20) NOT NULL DEFAULT 'OPEN',
    expected_date DATE,
    warehouse_id INT NOT NULL REFERENCES warehouses(warehouse_id),
    notes TEXT,
    created_at TIMESTAMPTZ DEFAULT NOW(),
    received_at TIMESTAMPTZ,
    created_by VARCHAR(100),
    external_id UUID UNIQUE NOT NULL,

    latest_inbound_id BIGINT
);

CREATE TABLE purchase_order_lines (
    po_line_id SERIAL PRIMARY KEY,
    po_id INT NOT NULL REFERENCES purchase_orders(po_id),
    item_id INT NOT NULL REFERENCES items(item_id),
    quantity_ordered INT NOT NULL,
    quantity_received INT NOT NULL DEFAULT 0,

    unit_cost DECIMAL(10,4),
    line_number INT NOT NULL,
    status VARCHAR(20) DEFAULT 'PENDING'
);

CREATE TABLE item_receipts (
    receipt_id SERIAL PRIMARY KEY,
    po_id INT REFERENCES purchase_orders(po_id),
    po_line_id INT REFERENCES purchase_order_lines(po_line_id),

    so_id INT,
    so_line_id INT,
    item_id INT NOT NULL REFERENCES items(item_id),
    quantity_received INT NOT NULL,
    bin_id INT NOT NULL REFERENCES bins(bin_id),
    warehouse_id INT NOT NULL REFERENCES warehouses(warehouse_id),
    lot_number VARCHAR(50),
    serial_number VARCHAR(100),
    received_by VARCHAR(100) NOT NULL,
    received_at TIMESTAMPTZ DEFAULT NOW(),
    notes VARCHAR(500),
    external_id UUID UNIQUE NOT NULL
);

CREATE TABLE sales_orders (
    so_id SERIAL PRIMARY KEY,
    so_number VARCHAR(128) NOT NULL UNIQUE,
    so_barcode VARCHAR(100),
    customer_name VARCHAR(200),
    customer_id VARCHAR(50),
    customer_phone VARCHAR(50),

    customer_email VARCHAR(255),
    customer_address TEXT,
    status VARCHAR(20) NOT NULL DEFAULT 'OPEN',
    priority INT DEFAULT 0,
    warehouse_id INT NOT NULL REFERENCES warehouses(warehouse_id),
    ship_method VARCHAR(50),
    ship_address VARCHAR(500),

    billing_address_name        VARCHAR(200),
    billing_address_line1       VARCHAR(200),
    billing_address_line2       VARCHAR(200),
    billing_address_city        VARCHAR(100),
    billing_address_state       VARCHAR(100),
    billing_address_postal_code VARCHAR(32),
    billing_address_country     VARCHAR(64),
    billing_address_phone       VARCHAR(64),
    shipping_address_name        VARCHAR(200),
    shipping_address_line1       VARCHAR(200),
    shipping_address_line2       VARCHAR(200),
    shipping_address_city        VARCHAR(100),
    shipping_address_state       VARCHAR(100),
    shipping_address_postal_code VARCHAR(32),
    shipping_address_country     VARCHAR(64),
    shipping_address_phone       VARCHAR(64),

    order_total            NUMERIC(12,2),
    customer_shipping_paid NUMERIC(12,2),

    memo TEXT,
    order_date TIMESTAMPTZ,
    ship_by_date DATE,
    created_at TIMESTAMPTZ DEFAULT NOW(),
    picked_at TIMESTAMPTZ,
    packed_at TIMESTAMPTZ,
    shipped_at TIMESTAMPTZ,
    carrier VARCHAR(100),
    tracking_number VARCHAR(255),
    created_by VARCHAR(100),
    external_id UUID UNIQUE NOT NULL,

    latest_inbound_id BIGINT,

    source_system VARCHAR(64),

    order_origin  VARCHAR(64),

    order_source            VARCHAR(20) NOT NULL DEFAULT 'web',
    external_txn_ref        VARCHAR(128),
    idempotency_key         VARCHAR(64) UNIQUE,
    idempotency_body_hash   CHAR(64),
    cached_response_body    JSONB,
    order_type              VARCHAR(20) NOT NULL DEFAULT 'sale'
                            CHECK (order_type IN ('sale','refund','backorder','replacement','exchange','return')),
    parent_so_id            INT REFERENCES sales_orders(so_id),
    refunded_at             TIMESTAMPTZ,
    refund_so_id            INT REFERENCES sales_orders(so_id),

    backorder_opened_at      TIMESTAMPTZ,
    backorder_fulfillable_at TIMESTAMPTZ,
    cancellation_reason      VARCHAR(50),

    printed_at              TIMESTAMPTZ,

    voided_at               TIMESTAMPTZ,
    voided_by               VARCHAR(255)
);

CREATE INDEX IF NOT EXISTS ix_sales_orders_unprinted
    ON sales_orders (status, ship_by_date)
    WHERE printed_at IS NULL;

CREATE INDEX IF NOT EXISTS ix_sales_orders_waiting_stock
    ON sales_orders (warehouse_id, backorder_opened_at)
    WHERE status = 'WAITING_STOCK';

CREATE TABLE sales_order_lines (
    so_line_id SERIAL PRIMARY KEY,
    so_id INT NOT NULL REFERENCES sales_orders(so_id),
    item_id INT NOT NULL REFERENCES items(item_id),
    quantity_ordered INT NOT NULL,
    quantity_allocated INT NOT NULL DEFAULT 0,
    quantity_picked INT NOT NULL DEFAULT 0,
    quantity_packed INT NOT NULL DEFAULT 0,
    quantity_shipped INT NOT NULL DEFAULT 0,
    line_number INT NOT NULL,
    status VARCHAR(20) DEFAULT 'PENDING',

    original_so_line_id INT REFERENCES sales_order_lines(so_line_id),

    quantity_received INT NOT NULL DEFAULT 0
);

ALTER TABLE item_receipts
    ADD CONSTRAINT item_receipts_so_id_fkey
        FOREIGN KEY (so_id) REFERENCES sales_orders(so_id),
    ADD CONSTRAINT item_receipts_so_line_id_fkey
        FOREIGN KEY (so_line_id) REFERENCES sales_order_lines(so_line_id);

CREATE TABLE pick_batches (
    batch_id SERIAL PRIMARY KEY,
    batch_number VARCHAR(50) NOT NULL UNIQUE,
    warehouse_id INT NOT NULL REFERENCES warehouses(warehouse_id),
    status VARCHAR(20) NOT NULL DEFAULT 'OPEN',
    assigned_to VARCHAR(100),
    total_orders INT DEFAULT 0,
    total_items INT DEFAULT 0,
    created_at TIMESTAMPTZ DEFAULT NOW(),
    started_at TIMESTAMPTZ,
    completed_at TIMESTAMPTZ
);

CREATE TABLE pick_batch_orders (
    batch_order_id SERIAL PRIMARY KEY,
    batch_id INT NOT NULL REFERENCES pick_batches(batch_id),
    so_id INT NOT NULL REFERENCES sales_orders(so_id),
    tote_number VARCHAR(50),
    UNIQUE(batch_id, so_id)
);

CREATE TABLE pick_tasks (
    pick_task_id SERIAL PRIMARY KEY,
    batch_id INT NOT NULL REFERENCES pick_batches(batch_id),
    so_id INT NOT NULL REFERENCES sales_orders(so_id),

    so_line_id INT REFERENCES sales_order_lines(so_line_id) ON DELETE SET NULL,
    item_id INT NOT NULL REFERENCES items(item_id),
    bin_id INT NOT NULL REFERENCES bins(bin_id),
    quantity_to_pick INT NOT NULL,
    quantity_picked INT NOT NULL DEFAULT 0,
    pick_sequence INT NOT NULL,
    tote_number VARCHAR(50),
    status VARCHAR(20) DEFAULT 'PENDING',
    picked_by VARCHAR(100),
    picked_at TIMESTAMPTZ,
    scan_confirmed BOOLEAN DEFAULT FALSE
);

CREATE INDEX ix_pick_tasks_batch_sequence ON pick_tasks(batch_id, pick_sequence);

CREATE TABLE wave_pick_orders (
    id SERIAL PRIMARY KEY,
    batch_id INTEGER NOT NULL REFERENCES pick_batches(batch_id),
    so_id INTEGER NOT NULL REFERENCES sales_orders(so_id),
    created_at TIMESTAMPTZ DEFAULT NOW(),
    UNIQUE(batch_id, so_id)
);

CREATE INDEX ix_wave_pick_orders_batch ON wave_pick_orders(batch_id);

CREATE TABLE wave_pick_breakdown (
    id SERIAL PRIMARY KEY,
    pick_task_id INTEGER NOT NULL REFERENCES pick_tasks(pick_task_id),
    so_id INTEGER NOT NULL REFERENCES sales_orders(so_id),
    so_line_id INTEGER REFERENCES sales_order_lines(so_line_id) ON DELETE SET NULL,
    quantity INTEGER NOT NULL,
    quantity_picked INTEGER DEFAULT 0,
    short_quantity INTEGER DEFAULT 0
);

CREATE INDEX ix_wave_pick_breakdown_task ON wave_pick_breakdown(pick_task_id);

CREATE TABLE bin_transfers (
    transfer_id SERIAL PRIMARY KEY,
    item_id INT NOT NULL REFERENCES items(item_id),
    from_bin_id INT NOT NULL REFERENCES bins(bin_id),
    to_bin_id INT NOT NULL REFERENCES bins(bin_id),
    warehouse_id INT NOT NULL REFERENCES warehouses(warehouse_id),
    quantity INT NOT NULL,
    transfer_type VARCHAR(20) NOT NULL,
    lot_number VARCHAR(50),
    reason VARCHAR(200),
    transferred_by VARCHAR(100) NOT NULL,
    transferred_at TIMESTAMPTZ DEFAULT NOW(),
    external_id UUID UNIQUE NOT NULL
);

CREATE TABLE cycle_counts (
    count_id SERIAL PRIMARY KEY,
    warehouse_id INT NOT NULL REFERENCES warehouses(warehouse_id),
    bin_id INT NOT NULL REFERENCES bins(bin_id),
    status VARCHAR(20) NOT NULL DEFAULT 'PENDING',
    assigned_to VARCHAR(100),
    created_at TIMESTAMPTZ DEFAULT NOW(),
    completed_at TIMESTAMPTZ,
    external_id UUID UNIQUE NOT NULL
);

CREATE TABLE cycle_count_lines (
    count_line_id SERIAL PRIMARY KEY,
    count_id INT NOT NULL REFERENCES cycle_counts(count_id),
    item_id INT NOT NULL REFERENCES items(item_id),
    expected_quantity INT NOT NULL,
    counted_quantity INT,

    scanned BOOLEAN DEFAULT FALSE,
    unexpected BOOLEAN DEFAULT FALSE,
    counted_by VARCHAR(100),
    counted_at TIMESTAMPTZ,
    CONSTRAINT uq_cycle_count_lines_count_item UNIQUE (count_id, item_id)
);

CREATE TABLE item_fulfillments (
    fulfillment_id SERIAL PRIMARY KEY,
    so_id INT NOT NULL REFERENCES sales_orders(so_id),
    warehouse_id INT NOT NULL REFERENCES warehouses(warehouse_id),
    tracking_number VARCHAR(100),
    carrier VARCHAR(50),
    ship_method VARCHAR(50),
    status VARCHAR(20) DEFAULT 'SHIPPED',
    shipped_by VARCHAR(100),
    shipped_at TIMESTAMPTZ DEFAULT NOW(),
    external_id UUID UNIQUE NOT NULL,
    pre_ship_status VARCHAR(20),
    voided_at TIMESTAMPTZ,
    voided_by VARCHAR(100),
    void_reason VARCHAR(500),
    shipping_cost NUMERIC(12,2)
);

CREATE TABLE item_fulfillment_lines (
    fulfillment_line_id SERIAL PRIMARY KEY,
    fulfillment_id INT NOT NULL REFERENCES item_fulfillments(fulfillment_id),
    so_line_id INT NOT NULL REFERENCES sales_order_lines(so_line_id),
    item_id INT NOT NULL REFERENCES items(item_id),
    quantity_shipped INT NOT NULL,
    bin_id INT NOT NULL REFERENCES bins(bin_id),
    lot_number VARCHAR(50),
    serial_number VARCHAR(100)
);

CREATE TABLE inventory_adjustments (
    adjustment_id SERIAL PRIMARY KEY,
    item_id INT NOT NULL REFERENCES items(item_id),
    bin_id INT NOT NULL REFERENCES bins(bin_id),
    warehouse_id INT NOT NULL REFERENCES warehouses(warehouse_id),
    quantity_change INT NOT NULL,
    reason_code VARCHAR(50) NOT NULL,
    reason_detail VARCHAR(500),
    status VARCHAR(20) NOT NULL DEFAULT 'PENDING',
    adjusted_by VARCHAR(100) NOT NULL,
    adjusted_at TIMESTAMPTZ DEFAULT NOW(),
    cycle_count_id INT REFERENCES cycle_counts(count_id),
    external_id UUID UNIQUE NOT NULL
);

CREATE SEQUENCE audit_log_log_id_seq;

CREATE TABLE audit_log (
    log_id BIGINT PRIMARY KEY NOT NULL,
    action_type VARCHAR(50) NOT NULL,
    entity_type VARCHAR(50) NOT NULL,
    entity_id INT NOT NULL,
    user_id VARCHAR(100) NOT NULL,
    device_id VARCHAR(100),
    warehouse_id INT REFERENCES warehouses(warehouse_id),
    details JSONB,
    created_at TIMESTAMPTZ DEFAULT NOW(),

    prev_hash BYTEA,
    row_hash BYTEA
);

CREATE INDEX ix_audit_log_action ON audit_log(action_type, created_at);
CREATE INDEX ix_audit_log_entity ON audit_log(entity_type, entity_id);

CREATE INDEX ix_audit_log_dashboard
    ON audit_log(action_type, created_at, user_id, warehouse_id)
    INCLUDE (entity_id, details);

CREATE EXTENSION IF NOT EXISTS pgcrypto;

CREATE TABLE audit_log_chain_head (
    singleton  BOOLEAN PRIMARY KEY DEFAULT TRUE CHECK (singleton),
    row_hash   BYTEA NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

INSERT INTO audit_log_chain_head (singleton, row_hash)
VALUES (TRUE, '\x00'::bytea);

CREATE OR REPLACE FUNCTION audit_log_chain_hash() RETURNS TRIGGER AS $$
DECLARE
    prev BYTEA;
    payload TEXT;
BEGIN

    LOCK TABLE audit_log_chain_head IN EXCLUSIVE MODE;
    NEW.log_id := nextval('audit_log_log_id_seq');
    SELECT row_hash INTO prev FROM audit_log_chain_head
     WHERE singleton = TRUE;
    NEW.prev_hash := COALESCE(prev, '\x00'::bytea);
    payload := COALESCE(NEW.action_type, '') || '|' ||
               COALESCE(NEW.entity_type, '') || '|' ||
               COALESCE(NEW.entity_id::text, '') || '|' ||
               COALESCE(NEW.user_id, '') || '|' ||
               COALESCE(NEW.warehouse_id::text, '') || '|' ||
               COALESCE(NEW.details::text, '') || '|' ||
               COALESCE(NEW.created_at::text, NOW()::text);

    NEW.row_hash := digest(NEW.prev_hash || convert_to(payload, 'UTF8'), 'sha256');
    UPDATE audit_log_chain_head
       SET row_hash = NEW.row_hash, updated_at = NOW()
     WHERE singleton = TRUE;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

CREATE TRIGGER audit_log_chain_before_insert
    BEFORE INSERT ON audit_log
    FOR EACH ROW EXECUTE FUNCTION audit_log_chain_hash();

CREATE OR REPLACE FUNCTION audit_log_reject_mutation() RETURNS TRIGGER AS $$
BEGIN
    RAISE EXCEPTION 'audit_log rows are append-only (V-025 tamper resistance)';
END;
$$ LANGUAGE plpgsql;

CREATE TRIGGER audit_log_no_update
    BEFORE UPDATE ON audit_log
    FOR EACH ROW EXECUTE FUNCTION audit_log_reject_mutation();

CREATE TRIGGER audit_log_no_delete
    BEFORE DELETE ON audit_log
    FOR EACH ROW EXECUTE FUNCTION audit_log_reject_mutation();

CREATE OR REPLACE FUNCTION verify_audit_log_chain() RETURNS BIGINT AS $$
DECLARE
    prev BYTEA := '\x00'::bytea;
    r RECORD;
    computed BYTEA;
    payload TEXT;
BEGIN
    FOR r IN SELECT * FROM audit_log ORDER BY log_id ASC LOOP
        IF r.prev_hash IS DISTINCT FROM prev THEN
            RETURN r.log_id;
        END IF;
        payload := COALESCE(r.action_type, '') || '|' ||
                   COALESCE(r.entity_type, '') || '|' ||
                   COALESCE(r.entity_id::text, '') || '|' ||
                   COALESCE(r.user_id, '') || '|' ||
                   COALESCE(r.warehouse_id::text, '') || '|' ||
                   COALESCE(r.details::text, '') || '|' ||
                   COALESCE(r.created_at::text, '');

        computed := digest(r.prev_hash || convert_to(payload, 'UTF8'), 'sha256');
        IF computed IS DISTINCT FROM r.row_hash THEN
            RETURN r.log_id;
        END IF;
        prev := r.row_hash;
    END LOOP;
    RETURN NULL;
END;
$$ LANGUAGE plpgsql;

CREATE TABLE users (
    user_id SERIAL PRIMARY KEY,
    username VARCHAR(50) NOT NULL UNIQUE,
    password_hash VARCHAR(255) NOT NULL,
    full_name VARCHAR(100) NOT NULL,
    role VARCHAR(20) NOT NULL DEFAULT 'USER',
    warehouse_id INT REFERENCES warehouses(warehouse_id),
    warehouse_ids INT[] DEFAULT '{}',
    allowed_functions TEXT[] DEFAULT '{}',
    is_active BOOLEAN DEFAULT TRUE,
    created_at TIMESTAMPTZ DEFAULT NOW(),
    last_login TIMESTAMPTZ,
    password_changed_at TIMESTAMPTZ,
    must_change_password BOOLEAN NOT NULL DEFAULT FALSE,
    external_id UUID UNIQUE NOT NULL
);

CREATE TABLE login_attempts (
    id SERIAL PRIMARY KEY,
    key VARCHAR(255) NOT NULL UNIQUE,
    attempts INT NOT NULL DEFAULT 0,
    locked_until TIMESTAMPTZ,
    last_attempt TIMESTAMPTZ DEFAULT NOW()
);

CREATE INDEX idx_login_attempts_key ON login_attempts (key);

CREATE TABLE app_settings (
    id SERIAL PRIMARY KEY,
    key VARCHAR(100) UNIQUE NOT NULL,
    value TEXT NOT NULL,
    updated_at TIMESTAMPTZ DEFAULT NOW()
);

CREATE TABLE preferred_bins (
    preferred_bin_id SERIAL PRIMARY KEY,
    item_id INT NOT NULL REFERENCES items(item_id),
    bin_id INT NOT NULL REFERENCES bins(bin_id),
    priority INT NOT NULL DEFAULT 1,
    notes VARCHAR(500),
    created_at TIMESTAMPTZ DEFAULT NOW(),
    updated_at TIMESTAMPTZ DEFAULT NOW(),
    UNIQUE(item_id, bin_id),

    CONSTRAINT preferred_bins_item_priority_key
        UNIQUE (item_id, priority) DEFERRABLE INITIALLY DEFERRED
);

CREATE INDEX ix_zones_warehouse ON zones(warehouse_id);

CREATE INDEX ix_purchase_orders_warehouse ON purchase_orders(warehouse_id);

CREATE INDEX ix_purchase_order_lines_po_item ON purchase_order_lines(po_id, item_id);
CREATE INDEX ix_sales_orders_warehouse ON sales_orders(warehouse_id);
CREATE INDEX ix_sales_order_lines_so ON sales_order_lines(so_id);

CREATE INDEX IF NOT EXISTS ix_sales_orders_source_system
    ON sales_orders (source_system) WHERE source_system IS NOT NULL;

CREATE INDEX idx_so_idempotency
    ON sales_orders (idempotency_key) WHERE idempotency_key IS NOT NULL;
CREATE INDEX idx_so_external_txn
    ON sales_orders (external_txn_ref) WHERE external_txn_ref IS NOT NULL;
CREATE INDEX idx_so_parent
    ON sales_orders (parent_so_id) WHERE parent_so_id IS NOT NULL;

CREATE INDEX ix_item_receipts_po ON item_receipts(po_id);
CREATE INDEX ix_item_receipts_po_line ON item_receipts(po_line_id);

CREATE INDEX ix_pick_batches_warehouse ON pick_batches(warehouse_id);
CREATE INDEX ix_pick_batch_orders_so ON pick_batch_orders(so_id);
CREATE INDEX ix_pick_tasks_so ON pick_tasks(so_id);
CREATE INDEX ix_pick_tasks_so_line ON pick_tasks(so_line_id);

CREATE INDEX ix_item_fulfillments_so ON item_fulfillments(so_id);
CREATE INDEX ix_fulfillment_lines_fulfillment ON item_fulfillment_lines(fulfillment_id);

CREATE INDEX ix_transfers_warehouse ON bin_transfers(warehouse_id);
CREATE INDEX ix_cycle_counts_warehouse ON cycle_counts(warehouse_id);
CREATE INDEX ix_cycle_count_lines_count ON cycle_count_lines(count_id);
CREATE INDEX ix_inventory_adjustments_warehouse ON inventory_adjustments(warehouse_id);

CREATE INDEX ix_audit_log_warehouse ON audit_log(warehouse_id);

CREATE TABLE connector_credentials (
    id SERIAL PRIMARY KEY,
    connector_name VARCHAR(64) NOT NULL,
    warehouse_id INT NOT NULL REFERENCES warehouses(warehouse_id),
    credential_key VARCHAR(128) NOT NULL,
    encrypted_value TEXT NOT NULL,

    credential_type VARCHAR(32) NOT NULL DEFAULT 'connector_api_key',
    created_at TIMESTAMPTZ DEFAULT NOW(),
    updated_at TIMESTAMPTZ DEFAULT NOW(),
    UNIQUE(connector_name, warehouse_id, credential_key)
);

CREATE TABLE sync_state (
    id SERIAL PRIMARY KEY,
    connector_name VARCHAR(64) NOT NULL,
    warehouse_id INT NOT NULL REFERENCES warehouses(warehouse_id),
    sync_type VARCHAR(32) NOT NULL,
    sync_status VARCHAR(16) DEFAULT 'idle',
    running_since TIMESTAMPTZ,
    run_id UUID,
    last_synced_at TIMESTAMPTZ,
    last_success_at TIMESTAMPTZ,
    last_error_at TIMESTAMPTZ,
    last_error_message TEXT,
    consecutive_errors INT DEFAULT 0,
    created_at TIMESTAMPTZ DEFAULT NOW(),
    updated_at TIMESTAMPTZ DEFAULT NOW(),
    UNIQUE(connector_name, warehouse_id, sync_type)
);

CREATE INDEX ix_sync_state_connector ON sync_state(connector_name, warehouse_id);

CREATE TABLE connectors (
    connector_id VARCHAR(64) PRIMARY KEY,
    display_name VARCHAR(128) NOT NULL,
    created_at   TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    updated_at   TIMESTAMPTZ  NOT NULL DEFAULT NOW()
);

CREATE TABLE consumer_groups (
    consumer_group_id VARCHAR(64)  PRIMARY KEY,
    connector_id      VARCHAR(64)  NOT NULL REFERENCES connectors(connector_id),
    last_cursor       BIGINT       NOT NULL DEFAULT 0,
    last_heartbeat    TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    subscription      JSONB        NOT NULL DEFAULT '{}'::jsonb,
    created_at        TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    updated_at        TIMESTAMPTZ  NOT NULL DEFAULT NOW()
);

CREATE INDEX ix_consumer_groups_connector ON consumer_groups (connector_id);

CREATE TABLE consumer_groups_tombstones (
    consumer_group_id      VARCHAR(64)  PRIMARY KEY,
    last_cursor_at_delete  BIGINT       NOT NULL DEFAULT 0,
    connector_id           VARCHAR(64),
    deleted_at             TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    deleted_by             VARCHAR(100)
);

CREATE TABLE inbound_source_systems_allowlist (
    source_system  VARCHAR(64)  PRIMARY KEY,
    kind           VARCHAR(16)  NOT NULL CHECK (kind IN ('connector','internal_tool','manual_import')),
    notes          TEXT,
    created_at     TIMESTAMPTZ  NOT NULL DEFAULT NOW()
);

ALTER TABLE sales_orders
    ADD CONSTRAINT sales_orders_source_system_fkey
    FOREIGN KEY (source_system)
    REFERENCES inbound_source_systems_allowlist(source_system);

CREATE TABLE inbound_source_systems_allowlist_audit (
    audit_id         BIGSERIAL    PRIMARY KEY,
    event_type       VARCHAR(16)  NOT NULL,
    rows_affected    INTEGER,
    sess_user        TEXT         NOT NULL,
    curr_user        TEXT         NOT NULL,
    backend_pid      INTEGER      NOT NULL,
    application_name TEXT,
    event_at         TIMESTAMPTZ  NOT NULL DEFAULT clock_timestamp()
);

CREATE INDEX inbound_source_systems_allowlist_audit_event_at
    ON inbound_source_systems_allowlist_audit (event_at DESC);

CREATE OR REPLACE FUNCTION inbound_source_systems_allowlist_audit_delete()
RETURNS TRIGGER LANGUAGE plpgsql AS $$
DECLARE
    _count INTEGER;
BEGIN
    SELECT COUNT(*) INTO _count FROM deleted_rows;
    INSERT INTO inbound_source_systems_allowlist_audit (
        event_type, rows_affected, sess_user, curr_user,
        backend_pid, application_name
    ) VALUES (
        'DELETE', _count, SESSION_USER, CURRENT_USER,
        pg_backend_pid(), current_setting('application_name', true)
    );
    RETURN NULL;
END;
$$;

CREATE TRIGGER tr_inbound_source_systems_allowlist_audit_delete
    AFTER DELETE ON inbound_source_systems_allowlist
    REFERENCING OLD TABLE AS deleted_rows
    FOR EACH STATEMENT EXECUTE FUNCTION inbound_source_systems_allowlist_audit_delete();

CREATE OR REPLACE FUNCTION inbound_source_systems_allowlist_audit_truncate()
RETURNS TRIGGER LANGUAGE plpgsql AS $$
BEGIN
    INSERT INTO inbound_source_systems_allowlist_audit (
        event_type, rows_affected, sess_user, curr_user,
        backend_pid, application_name
    ) VALUES (
        'TRUNCATE', NULL, SESSION_USER, CURRENT_USER,
        pg_backend_pid(), current_setting('application_name', true)
    );
    RETURN NULL;
END;
$$;

CREATE TRIGGER tr_inbound_source_systems_allowlist_audit_truncate
    AFTER TRUNCATE ON inbound_source_systems_allowlist
    FOR EACH STATEMENT EXECUTE FUNCTION inbound_source_systems_allowlist_audit_truncate();

CREATE TABLE wms_tokens (
    token_id          BIGSERIAL     PRIMARY KEY,
    token_name        VARCHAR(128)  NOT NULL,
    token_hash        CHAR(64)      UNIQUE NOT NULL,
    warehouse_ids     BIGINT[]      NOT NULL DEFAULT '{}',
    event_types       TEXT[]        NOT NULL DEFAULT '{}',
    endpoints         TEXT[]        NOT NULL DEFAULT '{}',
    connector_id      VARCHAR(64)   REFERENCES connectors(connector_id),
    source_system     VARCHAR(64)   REFERENCES inbound_source_systems_allowlist(source_system),
    inbound_resources TEXT[]        NOT NULL DEFAULT '{}',
    mapping_override  BOOLEAN       NOT NULL DEFAULT FALSE,
    mapping_overrides JSONB         NOT NULL DEFAULT '{}'::jsonb,
    status            VARCHAR(16)   NOT NULL DEFAULT 'active',
    created_at        TIMESTAMPTZ   NOT NULL DEFAULT NOW(),
    rotated_at        TIMESTAMPTZ   NOT NULL DEFAULT NOW(),
    expires_at        TIMESTAMPTZ   NOT NULL DEFAULT (NOW() + INTERVAL '1 year'),
    revoked_at        TIMESTAMPTZ,
    last_used_at      TIMESTAMPTZ
);

CREATE INDEX wms_tokens_status_rotated ON wms_tokens (status, rotated_at);

CREATE TABLE wms_tokens_audit (
    audit_id        BIGSERIAL    PRIMARY KEY,
    event_type      VARCHAR(16)  NOT NULL,
    rows_affected   INTEGER,
    sess_user       TEXT         NOT NULL,
    curr_user       TEXT         NOT NULL,
    backend_pid     INTEGER      NOT NULL,
    application_name TEXT,
    event_at        TIMESTAMPTZ  NOT NULL DEFAULT clock_timestamp()
);

CREATE INDEX wms_tokens_audit_event_at ON wms_tokens_audit (event_at DESC);

CREATE OR REPLACE FUNCTION wms_tokens_audit_delete()
RETURNS TRIGGER LANGUAGE plpgsql AS $$
DECLARE
    _count INTEGER;
BEGIN
    SELECT COUNT(*) INTO _count FROM deleted_rows;
    INSERT INTO wms_tokens_audit (
        event_type, rows_affected, sess_user, curr_user,
        backend_pid, application_name
    ) VALUES (
        'DELETE', _count, SESSION_USER, CURRENT_USER,
        pg_backend_pid(), current_setting('application_name', true)
    );
    RETURN NULL;
END;
$$;

CREATE TRIGGER tr_wms_tokens_audit_delete
    AFTER DELETE ON wms_tokens
    REFERENCING OLD TABLE AS deleted_rows
    FOR EACH STATEMENT EXECUTE FUNCTION wms_tokens_audit_delete();

CREATE OR REPLACE FUNCTION wms_tokens_audit_truncate()
RETURNS TRIGGER LANGUAGE plpgsql AS $$
BEGIN
    INSERT INTO wms_tokens_audit (
        event_type, rows_affected, sess_user, curr_user,
        backend_pid, application_name
    ) VALUES (
        'TRUNCATE', NULL, SESSION_USER, CURRENT_USER,
        pg_backend_pid(), current_setting('application_name', true)
    );
    RETURN NULL;
END;
$$;

CREATE TRIGGER tr_wms_tokens_audit_truncate
    AFTER TRUNCATE ON wms_tokens
    FOR EACH STATEMENT EXECUTE FUNCTION wms_tokens_audit_truncate();

CREATE OR REPLACE FUNCTION wms_tokens_revocation_notify()
RETURNS TRIGGER LANGUAGE plpgsql AS $$
BEGIN
    IF NEW.revoked_at IS NOT NULL
       AND (OLD.revoked_at IS NULL OR OLD.revoked_at <> NEW.revoked_at)
    THEN

        IF NEW.status IS DISTINCT FROM 'revoked' THEN
            UPDATE wms_tokens
               SET status = 'revoked'
             WHERE token_id = NEW.token_id;
        END IF;
        PERFORM pg_notify(
            'wms_token_revocations',
            NEW.token_id::text
        );
    END IF;
    RETURN NULL;
END;
$$;

CREATE TRIGGER tr_wms_tokens_revocation_notify
    AFTER UPDATE OF revoked_at ON wms_tokens
    FOR EACH ROW
    EXECUTE FUNCTION wms_tokens_revocation_notify();

CREATE TABLE cross_system_mappings (
    mapping_id       BIGSERIAL    PRIMARY KEY,
    source_system    VARCHAR(64)  NOT NULL REFERENCES inbound_source_systems_allowlist(source_system),
    source_type      VARCHAR(32)  NOT NULL,
    source_id        VARCHAR(128) NOT NULL,
    canonical_type   VARCHAR(32)  NOT NULL,
    canonical_id     UUID         NOT NULL,
    first_seen_at    TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    last_updated_at  TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    CHECK (source_type    IN ('sales_order','item','customer','vendor','purchase_order')),
    CHECK (canonical_type IN ('sales_order','item','customer','vendor','purchase_order'))
);

CREATE UNIQUE INDEX cross_system_mappings_source_unique
    ON cross_system_mappings (source_system, source_type, source_id);

CREATE INDEX cross_system_mappings_canonical
    ON cross_system_mappings (canonical_type, canonical_id);

CREATE TABLE cross_system_mappings_audit (
    audit_id         BIGSERIAL    PRIMARY KEY,
    event_type       VARCHAR(16)  NOT NULL,
    rows_affected    INTEGER,
    sess_user        TEXT         NOT NULL,
    curr_user        TEXT         NOT NULL,
    backend_pid      INTEGER      NOT NULL,
    application_name TEXT,
    event_at         TIMESTAMPTZ  NOT NULL DEFAULT clock_timestamp()
);

CREATE INDEX cross_system_mappings_audit_event_at
    ON cross_system_mappings_audit (event_at DESC);

CREATE OR REPLACE FUNCTION cross_system_mappings_audit_delete()
RETURNS TRIGGER LANGUAGE plpgsql AS $$
DECLARE
    _count INTEGER;
BEGIN
    SELECT COUNT(*) INTO _count FROM deleted_rows;
    INSERT INTO cross_system_mappings_audit (
        event_type, rows_affected, sess_user, curr_user,
        backend_pid, application_name
    ) VALUES (
        'DELETE', _count, SESSION_USER, CURRENT_USER,
        pg_backend_pid(), current_setting('application_name', true)
    );
    RETURN NULL;
END;
$$;

CREATE TRIGGER tr_cross_system_mappings_audit_delete
    AFTER DELETE ON cross_system_mappings
    REFERENCING OLD TABLE AS deleted_rows
    FOR EACH STATEMENT EXECUTE FUNCTION cross_system_mappings_audit_delete();

CREATE OR REPLACE FUNCTION cross_system_mappings_audit_truncate()
RETURNS TRIGGER LANGUAGE plpgsql AS $$
BEGIN
    INSERT INTO cross_system_mappings_audit (
        event_type, rows_affected, sess_user, curr_user,
        backend_pid, application_name
    ) VALUES (
        'TRUNCATE', NULL, SESSION_USER, CURRENT_USER,
        pg_backend_pid(), current_setting('application_name', true)
    );
    RETURN NULL;
END;
$$;

CREATE TRIGGER tr_cross_system_mappings_audit_truncate
    AFTER TRUNCATE ON cross_system_mappings
    FOR EACH STATEMENT EXECUTE FUNCTION cross_system_mappings_audit_truncate();

CREATE TABLE inbound_sales_orders (
    inbound_id            BIGSERIAL    PRIMARY KEY,
    source_system         VARCHAR(64)  NOT NULL REFERENCES inbound_source_systems_allowlist(source_system),
    external_id           VARCHAR(128) NOT NULL,
    external_version      VARCHAR(64)  NOT NULL,
    canonical_id          UUID         NOT NULL,
    canonical_payload     JSONB        NOT NULL,
    source_payload        JSONB,
    received_at           TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    status                VARCHAR(16)  NOT NULL DEFAULT 'applied',
    superseded_at         TIMESTAMPTZ,
    ingested_via_token_id BIGINT       NOT NULL REFERENCES wms_tokens(token_id) ON DELETE RESTRICT,
    CHECK (status IN ('applied','superseded'))
);

CREATE UNIQUE INDEX inbound_sales_orders_idempotency
    ON inbound_sales_orders (source_system, external_id, external_version);

CREATE INDEX inbound_sales_orders_current
    ON inbound_sales_orders (source_system, external_id, received_at DESC)
    WHERE status = 'applied';

CREATE INDEX inbound_sales_orders_canonical
    ON inbound_sales_orders (canonical_id);

CREATE TABLE inbound_items (
    inbound_id            BIGSERIAL    PRIMARY KEY,
    source_system         VARCHAR(64)  NOT NULL REFERENCES inbound_source_systems_allowlist(source_system),
    external_id           VARCHAR(128) NOT NULL,
    external_version      VARCHAR(64)  NOT NULL,
    canonical_id          UUID         NOT NULL,
    canonical_payload     JSONB        NOT NULL,
    source_payload        JSONB,
    received_at           TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    status                VARCHAR(16)  NOT NULL DEFAULT 'applied',
    superseded_at         TIMESTAMPTZ,
    ingested_via_token_id BIGINT       NOT NULL REFERENCES wms_tokens(token_id) ON DELETE RESTRICT,
    CHECK (status IN ('applied','superseded'))
);

CREATE UNIQUE INDEX inbound_items_idempotency
    ON inbound_items (source_system, external_id, external_version);

CREATE INDEX inbound_items_current
    ON inbound_items (source_system, external_id, received_at DESC)
    WHERE status = 'applied';

CREATE INDEX inbound_items_canonical
    ON inbound_items (canonical_id);

CREATE TABLE customers (
    canonical_id      UUID         PRIMARY KEY DEFAULT gen_random_uuid(),
    external_id       UUID         UNIQUE NOT NULL DEFAULT gen_random_uuid(),
    customer_name     VARCHAR(200),
    email             VARCHAR(255),
    phone             VARCHAR(50),
    billing_address   TEXT,
    shipping_address  TEXT,
    tax_id            VARCHAR(64),
    is_active         BOOLEAN,
    created_at        TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    updated_at        TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    latest_inbound_id BIGINT       NOT NULL DEFAULT 0
);

CREATE TABLE inbound_customers (
    inbound_id            BIGSERIAL    PRIMARY KEY,
    source_system         VARCHAR(64)  NOT NULL REFERENCES inbound_source_systems_allowlist(source_system),
    external_id           VARCHAR(128) NOT NULL,
    external_version      VARCHAR(64)  NOT NULL,
    canonical_id          UUID         NOT NULL,
    canonical_payload     JSONB        NOT NULL,
    source_payload        JSONB,
    received_at           TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    status                VARCHAR(16)  NOT NULL DEFAULT 'applied',
    superseded_at         TIMESTAMPTZ,
    ingested_via_token_id BIGINT       NOT NULL REFERENCES wms_tokens(token_id) ON DELETE RESTRICT,
    CHECK (status IN ('applied','superseded'))
);

CREATE UNIQUE INDEX inbound_customers_idempotency
    ON inbound_customers (source_system, external_id, external_version);

CREATE INDEX inbound_customers_current
    ON inbound_customers (source_system, external_id, received_at DESC)
    WHERE status = 'applied';

CREATE INDEX inbound_customers_canonical
    ON inbound_customers (canonical_id);

CREATE TABLE vendors (
    canonical_id      UUID         PRIMARY KEY DEFAULT gen_random_uuid(),
    external_id       UUID         UNIQUE NOT NULL DEFAULT gen_random_uuid(),
    vendor_name       VARCHAR(200),
    contact_name      VARCHAR(200),
    email             VARCHAR(255),
    phone             VARCHAR(50),
    billing_address   TEXT,
    remit_to_address  TEXT,
    tax_id            VARCHAR(64),
    payment_terms     VARCHAR(64),
    is_active         BOOLEAN,
    created_at        TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    updated_at        TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    latest_inbound_id BIGINT       NOT NULL DEFAULT 0
);

CREATE TABLE inbound_vendors (
    inbound_id            BIGSERIAL    PRIMARY KEY,
    source_system         VARCHAR(64)  NOT NULL REFERENCES inbound_source_systems_allowlist(source_system),
    external_id           VARCHAR(128) NOT NULL,
    external_version      VARCHAR(64)  NOT NULL,
    canonical_id          UUID         NOT NULL,
    canonical_payload     JSONB        NOT NULL,
    source_payload        JSONB,
    received_at           TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    status                VARCHAR(16)  NOT NULL DEFAULT 'applied',
    superseded_at         TIMESTAMPTZ,
    ingested_via_token_id BIGINT       NOT NULL REFERENCES wms_tokens(token_id) ON DELETE RESTRICT,
    CHECK (status IN ('applied','superseded'))
);

CREATE UNIQUE INDEX inbound_vendors_idempotency
    ON inbound_vendors (source_system, external_id, external_version);

CREATE INDEX inbound_vendors_current
    ON inbound_vendors (source_system, external_id, received_at DESC)
    WHERE status = 'applied';

CREATE INDEX inbound_vendors_canonical
    ON inbound_vendors (canonical_id);

CREATE TABLE inbound_purchase_orders (
    inbound_id            BIGSERIAL    PRIMARY KEY,
    source_system         VARCHAR(64)  NOT NULL REFERENCES inbound_source_systems_allowlist(source_system),
    external_id           VARCHAR(128) NOT NULL,
    external_version      VARCHAR(64)  NOT NULL,
    canonical_id          UUID         NOT NULL,
    canonical_payload     JSONB        NOT NULL,
    source_payload        JSONB,
    received_at           TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    status                VARCHAR(16)  NOT NULL DEFAULT 'applied',
    superseded_at         TIMESTAMPTZ,
    ingested_via_token_id BIGINT       NOT NULL REFERENCES wms_tokens(token_id) ON DELETE RESTRICT,
    CHECK (status IN ('applied','superseded'))
);

CREATE UNIQUE INDEX inbound_purchase_orders_idempotency
    ON inbound_purchase_orders (source_system, external_id, external_version);

CREATE INDEX inbound_purchase_orders_current
    ON inbound_purchase_orders (source_system, external_id, received_at DESC)
    WHERE status = 'applied';

CREATE INDEX inbound_purchase_orders_canonical
    ON inbound_purchase_orders (canonical_id);

CREATE TABLE inbound_cleanup_runs (
    run_id          BIGSERIAL    PRIMARY KEY,
    resource        VARCHAR(32)  NOT NULL,
    started_at      TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    finished_at     TIMESTAMPTZ,
    rows_nullified  INTEGER      NOT NULL DEFAULT 0,
    retention_days  INTEGER      NOT NULL,
    status          VARCHAR(16)  NOT NULL DEFAULT 'running',
    error_message   TEXT,
    CHECK (resource IN ('sales_orders','items','customers','vendors','purchase_orders')),
    CHECK (status   IN ('running','succeeded','failed'))
);

CREATE INDEX inbound_cleanup_runs_resource_started
    ON inbound_cleanup_runs (resource, started_at DESC);

CREATE INDEX inbound_cleanup_runs_status_started
    ON inbound_cleanup_runs (status, started_at DESC)
    WHERE status = 'failed';

CREATE TABLE snapshot_scans (
    scan_id              UUID          PRIMARY KEY,
    pg_snapshot_id       TEXT,
    snapshot_event_id    BIGINT,
    warehouse_id         INTEGER       NOT NULL,
    started_at           TIMESTAMPTZ   NOT NULL DEFAULT NOW(),
    last_accessed_at     TIMESTAMPTZ   NOT NULL DEFAULT NOW(),
    status               VARCHAR(16)   NOT NULL DEFAULT 'pending',
    created_by_token_id  BIGINT        REFERENCES wms_tokens(token_id)
);

CREATE INDEX snapshot_scans_status_started ON snapshot_scans (status, started_at);

CREATE OR REPLACE FUNCTION notify_snapshot_scans_pending()
RETURNS TRIGGER LANGUAGE plpgsql AS $$
BEGIN
    IF NEW.status = 'pending' THEN
        PERFORM pg_notify('snapshot_scans_pending', NEW.scan_id::text);
    END IF;
    RETURN NEW;
END $$;

CREATE TRIGGER tr_snapshot_scans_notify
    AFTER INSERT ON snapshot_scans
    FOR EACH ROW EXECUTE FUNCTION notify_snapshot_scans_pending();

CREATE TABLE integration_events (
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

CREATE INDEX ix_integration_events_warehouse_event
    ON integration_events (warehouse_id, event_id);
CREATE INDEX ix_integration_events_type_event
    ON integration_events (event_type, event_id);
CREATE INDEX ix_integration_events_visible_at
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

CREATE CONSTRAINT TRIGGER tr_integration_events_visible_at
    AFTER INSERT ON integration_events
    DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION set_integration_event_visible_at();

CREATE OR REPLACE FUNCTION notify_integration_event_visible()
RETURNS TRIGGER LANGUAGE plpgsql AS $$
BEGIN
    IF NEW.visible_at IS NOT NULL AND OLD.visible_at IS NULL THEN
        PERFORM pg_notify('integration_events_visible', NEW.event_id::text);
    END IF;
    RETURN NEW;
END;
$$;

CREATE TRIGGER tr_integration_events_notify
    AFTER UPDATE OF visible_at ON integration_events
    FOR EACH ROW
    EXECUTE FUNCTION notify_integration_event_visible();

CREATE TABLE webhook_subscriptions (
    subscription_id          UUID         PRIMARY KEY DEFAULT gen_random_uuid(),
    connector_id             VARCHAR(64)  NOT NULL REFERENCES connectors(connector_id),
    display_name             VARCHAR(128) NOT NULL,
    delivery_url             TEXT         NOT NULL,
    subscription_filter      JSONB        NOT NULL DEFAULT '{}'::jsonb,
    last_delivered_event_id  BIGINT       NOT NULL DEFAULT 0,
    status                   VARCHAR(16)  NOT NULL DEFAULT 'active',
    pause_reason             VARCHAR(32),
    rate_limit_per_second    INTEGER      NOT NULL DEFAULT 50,
    pending_ceiling          INTEGER      NOT NULL DEFAULT 10000,
    dlq_ceiling              INTEGER      NOT NULL DEFAULT 1000,
    created_at               TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    updated_at               TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    CONSTRAINT webhook_subscriptions_delivery_url_scheme
        CHECK (delivery_url ~ '^https?://'),
    CONSTRAINT webhook_subscriptions_rate_limit_range
        CHECK (rate_limit_per_second BETWEEN 1 AND 100),
    CONSTRAINT webhook_subscriptions_pending_ceiling_range
        CHECK (pending_ceiling BETWEEN 100 AND 100000),
    CONSTRAINT webhook_subscriptions_dlq_ceiling_range
        CHECK (dlq_ceiling BETWEEN 10 AND 10000),

    CONSTRAINT webhook_subscriptions_status_enum
        CHECK (status IN ('active', 'paused', 'revoked')),
    CONSTRAINT webhook_subscriptions_pause_reason_enum
        CHECK (
            pause_reason IS NULL
            OR pause_reason IN (
                'manual',
                'pending_ceiling',
                'dlq_ceiling',
                'malformed_filter'
            )
        )
);

CREATE INDEX webhook_subscriptions_status
    ON webhook_subscriptions (status)
    WHERE status = 'active';

CREATE TABLE webhook_secrets (
    subscription_id     UUID         NOT NULL REFERENCES webhook_subscriptions(subscription_id) ON DELETE CASCADE,
    generation          SMALLINT     NOT NULL,
    secret_ciphertext   BYTEA        NOT NULL,
    created_at          TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    expires_at          TIMESTAMPTZ,
    PRIMARY KEY (subscription_id, generation),
    CONSTRAINT webhook_secrets_generation_range
        CHECK (generation IN (1, 2))
);

CREATE TABLE webhook_deliveries (
    delivery_id          BIGSERIAL    PRIMARY KEY,
    subscription_id      UUID         NOT NULL REFERENCES webhook_subscriptions(subscription_id) ON DELETE RESTRICT,
    event_id             BIGINT       NOT NULL,
    attempt_number       SMALLINT     NOT NULL,
    status               VARCHAR(16)  NOT NULL,
    scheduled_at         TIMESTAMPTZ  NOT NULL,
    attempted_at         TIMESTAMPTZ,
    completed_at         TIMESTAMPTZ,
    http_status          SMALLINT,
    response_body_hash   CHAR(64),
    response_time_ms     INTEGER,
    error_kind           VARCHAR(32),
    error_detail         VARCHAR(512),
    secret_generation    SMALLINT     NOT NULL,
    CONSTRAINT webhook_deliveries_attempt_number_range
        CHECK (attempt_number BETWEEN 1 AND 8),
    CONSTRAINT webhook_deliveries_status_enum
        CHECK (status IN ('pending', 'in_flight', 'succeeded', 'failed', 'dlq'))
);

CREATE INDEX webhook_deliveries_dispatch
    ON webhook_deliveries (subscription_id, scheduled_at)
    WHERE status = 'pending';

CREATE INDEX webhook_deliveries_latest
    ON webhook_deliveries (subscription_id, event_id, delivery_id DESC);

CREATE INDEX webhook_deliveries_dlq
    ON webhook_deliveries (subscription_id, completed_at)
    WHERE status = 'dlq';

CREATE INDEX webhook_deliveries_pending_count
    ON webhook_deliveries (subscription_id)
    WHERE status IN ('pending', 'in_flight');

CREATE TABLE webhook_subscriptions_audit (
    audit_id          BIGSERIAL    PRIMARY KEY,
    event_type        VARCHAR(16)  NOT NULL,
    rows_affected     INTEGER,
    sess_user         TEXT         NOT NULL,
    curr_user         TEXT         NOT NULL,
    backend_pid       INTEGER      NOT NULL,
    application_name  TEXT,
    event_at          TIMESTAMPTZ  NOT NULL DEFAULT clock_timestamp()
);

CREATE INDEX webhook_subscriptions_audit_event_at
    ON webhook_subscriptions_audit (event_at DESC);

CREATE OR REPLACE FUNCTION webhook_subscriptions_audit_delete()
RETURNS TRIGGER LANGUAGE plpgsql AS $$
DECLARE
    _count INTEGER;
BEGIN
    SELECT COUNT(*) INTO _count FROM deleted_rows;
    INSERT INTO webhook_subscriptions_audit (
        event_type, rows_affected, sess_user, curr_user,
        backend_pid, application_name
    ) VALUES (
        'DELETE', _count, SESSION_USER, CURRENT_USER,
        pg_backend_pid(), current_setting('application_name', true)
    );
    RETURN NULL;
END;
$$;

CREATE TRIGGER tr_webhook_subscriptions_audit_delete
    AFTER DELETE ON webhook_subscriptions
    REFERENCING OLD TABLE AS deleted_rows
    FOR EACH STATEMENT EXECUTE FUNCTION webhook_subscriptions_audit_delete();

CREATE OR REPLACE FUNCTION webhook_subscriptions_audit_truncate()
RETURNS TRIGGER LANGUAGE plpgsql AS $$
BEGIN
    INSERT INTO webhook_subscriptions_audit (
        event_type, rows_affected, sess_user, curr_user,
        backend_pid, application_name
    ) VALUES (
        'TRUNCATE', NULL, SESSION_USER, CURRENT_USER,
        pg_backend_pid(), current_setting('application_name', true)
    );
    RETURN NULL;
END;
$$;

CREATE TRIGGER tr_webhook_subscriptions_audit_truncate
    AFTER TRUNCATE ON webhook_subscriptions
    FOR EACH STATEMENT EXECUTE FUNCTION webhook_subscriptions_audit_truncate();

CREATE TABLE webhook_secrets_audit (
    audit_id          BIGSERIAL    PRIMARY KEY,
    event_type        VARCHAR(16)  NOT NULL,
    rows_affected     INTEGER,
    sess_user         TEXT         NOT NULL,
    curr_user         TEXT         NOT NULL,
    backend_pid       INTEGER      NOT NULL,
    application_name  TEXT,
    event_at          TIMESTAMPTZ  NOT NULL DEFAULT clock_timestamp()
);

CREATE INDEX webhook_secrets_audit_event_at
    ON webhook_secrets_audit (event_at DESC);

CREATE OR REPLACE FUNCTION webhook_secrets_audit_delete()
RETURNS TRIGGER LANGUAGE plpgsql AS $$
DECLARE
    _count INTEGER;
BEGIN
    SELECT COUNT(*) INTO _count FROM deleted_rows;
    INSERT INTO webhook_secrets_audit (
        event_type, rows_affected, sess_user, curr_user,
        backend_pid, application_name
    ) VALUES (
        'DELETE', _count, SESSION_USER, CURRENT_USER,
        pg_backend_pid(), current_setting('application_name', true)
    );
    RETURN NULL;
END;
$$;

CREATE TRIGGER tr_webhook_secrets_audit_delete
    AFTER DELETE ON webhook_secrets
    REFERENCING OLD TABLE AS deleted_rows
    FOR EACH STATEMENT EXECUTE FUNCTION webhook_secrets_audit_delete();

CREATE OR REPLACE FUNCTION webhook_secrets_audit_truncate()
RETURNS TRIGGER LANGUAGE plpgsql AS $$
BEGIN
    INSERT INTO webhook_secrets_audit (
        event_type, rows_affected, sess_user, curr_user,
        backend_pid, application_name
    ) VALUES (
        'TRUNCATE', NULL, SESSION_USER, CURRENT_USER,
        pg_backend_pid(), current_setting('application_name', true)
    );
    RETURN NULL;
END;
$$;

CREATE TRIGGER tr_webhook_secrets_audit_truncate
    AFTER TRUNCATE ON webhook_secrets
    FOR EACH STATEMENT EXECUTE FUNCTION webhook_secrets_audit_truncate();

CREATE TABLE webhook_deliveries_audit (
    audit_id          BIGSERIAL    PRIMARY KEY,
    event_type        VARCHAR(16)  NOT NULL,
    rows_affected     INTEGER,
    sess_user         TEXT         NOT NULL,
    curr_user         TEXT         NOT NULL,
    backend_pid       INTEGER      NOT NULL,
    application_name  TEXT,
    event_at          TIMESTAMPTZ  NOT NULL DEFAULT clock_timestamp()
);

CREATE INDEX webhook_deliveries_audit_event_at
    ON webhook_deliveries_audit (event_at DESC);

CREATE OR REPLACE FUNCTION webhook_deliveries_audit_delete()
RETURNS TRIGGER LANGUAGE plpgsql AS $$
DECLARE
    _count INTEGER;
BEGIN
    SELECT COUNT(*) INTO _count FROM deleted_rows;
    INSERT INTO webhook_deliveries_audit (
        event_type, rows_affected, sess_user, curr_user,
        backend_pid, application_name
    ) VALUES (
        'DELETE', _count, SESSION_USER, CURRENT_USER,
        pg_backend_pid(), current_setting('application_name', true)
    );
    RETURN NULL;
END;
$$;

CREATE TRIGGER tr_webhook_deliveries_audit_delete
    AFTER DELETE ON webhook_deliveries
    REFERENCING OLD TABLE AS deleted_rows
    FOR EACH STATEMENT EXECUTE FUNCTION webhook_deliveries_audit_delete();

CREATE OR REPLACE FUNCTION webhook_deliveries_audit_truncate()
RETURNS TRIGGER LANGUAGE plpgsql AS $$
BEGIN
    INSERT INTO webhook_deliveries_audit (
        event_type, rows_affected, sess_user, curr_user,
        backend_pid, application_name
    ) VALUES (
        'TRUNCATE', NULL, SESSION_USER, CURRENT_USER,
        pg_backend_pid(), current_setting('application_name', true)
    );
    RETURN NULL;
END;
$$;

CREATE TRIGGER tr_webhook_deliveries_audit_truncate
    AFTER TRUNCATE ON webhook_deliveries
    FOR EACH STATEMENT EXECUTE FUNCTION webhook_deliveries_audit_truncate();

CREATE TABLE webhook_subscriptions_tombstones (
    tombstone_id            BIGSERIAL    PRIMARY KEY,
    subscription_id         UUID         NOT NULL,
    delivery_url_at_delete  TEXT         NOT NULL,
    delivery_url_canonical  TEXT         NOT NULL,
    connector_id            VARCHAR(64)  NOT NULL,
    deleted_at              TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    deleted_by              INTEGER      NOT NULL REFERENCES users(user_id),
    acknowledged_at         TIMESTAMPTZ,
    acknowledged_by         INTEGER      REFERENCES users(user_id)
);

CREATE INDEX webhook_subscriptions_tombstones_canonical_unack
    ON webhook_subscriptions_tombstones (delivery_url_canonical)
    WHERE acknowledged_at IS NULL;

CREATE TABLE notification_webhooks (
    webhook_id    SERIAL PRIMARY KEY,
    warehouse_id  INT NOT NULL REFERENCES warehouses(warehouse_id),
    channel_kind  VARCHAR(20) NOT NULL,

    url           TEXT NOT NULL,
    event_filter  TEXT[] NOT NULL DEFAULT
                  ARRAY['backorder.opened','backorder.fulfillable'],
    enabled       BOOLEAN NOT NULL DEFAULT TRUE,

    secret        VARCHAR(128),
    created_at    TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    created_by    VARCHAR(100) NOT NULL,
    external_id   UUID UNIQUE NOT NULL
);

CREATE INDEX ix_notification_webhooks_active
    ON notification_webhooks (warehouse_id, channel_kind)
    WHERE enabled = TRUE;

CREATE TABLE transfer_orders (
    to_id                     SERIAL PRIMARY KEY,
    to_number                 VARCHAR(32) NOT NULL UNIQUE,
    source_warehouse_id       INT NOT NULL REFERENCES warehouses(warehouse_id),
    destination_warehouse_id  INT NOT NULL REFERENCES warehouses(warehouse_id),
    status                    VARCHAR(24) NOT NULL DEFAULT 'OPEN'
                                CHECK (status IN ('OPEN','PARTIALLY_PICKED','AWAITING_APPROVAL','APPROVED','CLOSED','CANCELLED')),
    created_by                VARCHAR(100) NOT NULL,
    notes                     TEXT,
    external_id               UUID NOT NULL UNIQUE,
    created_at                TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at                TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT transfer_orders_warehouses_distinct
        CHECK (source_warehouse_id <> destination_warehouse_id)
);

CREATE INDEX ix_transfer_orders_source ON transfer_orders(source_warehouse_id, status);
CREATE INDEX ix_transfer_orders_dest   ON transfer_orders(destination_warehouse_id, status);
CREATE INDEX ix_transfer_orders_status ON transfer_orders(status, created_at);

CREATE TABLE transfer_order_lines (
    to_line_id      SERIAL PRIMARY KEY,
    to_id           INT NOT NULL REFERENCES transfer_orders(to_id) ON DELETE CASCADE,
    item_id         INT NOT NULL REFERENCES items(item_id),
    line_number     INT NOT NULL,
    requested_qty   INT NOT NULL CHECK (requested_qty > 0),
    committed_qty   INT NOT NULL DEFAULT 0 CHECK (committed_qty >= 0),
    picked_qty      INT NOT NULL DEFAULT 0 CHECK (picked_qty >= 0),
    approved_qty    INT NOT NULL DEFAULT 0 CHECK (approved_qty >= 0),
    status          VARCHAR(24) NOT NULL DEFAULT 'PENDING'
                      CHECK (status IN ('PENDING','PARTIALLY_PICKED','PICKED','APPROVED','SHORT_CLOSED')),
    UNIQUE (to_id, line_number),
    CHECK (committed_qty <= requested_qty),
    CHECK (picked_qty <= committed_qty),
    CHECK (approved_qty <= picked_qty)
);

CREATE INDEX ix_transfer_order_lines_to   ON transfer_order_lines(to_id);
CREATE INDEX ix_transfer_order_lines_item ON transfer_order_lines(item_id);

CREATE TABLE transfer_order_approvals (
    to_approval_id    SERIAL PRIMARY KEY,
    to_id             INT NOT NULL REFERENCES transfer_orders(to_id) ON DELETE CASCADE,
    submitted_by      VARCHAR(100) NOT NULL,
    submitted_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    approved_by       VARCHAR(100),
    approved_at       TIMESTAMPTZ,
    rejected_at       TIMESTAMPTZ,
    rejection_reason  TEXT,
    lines_snapshot    JSONB NOT NULL,
    status            VARCHAR(16) NOT NULL DEFAULT 'PENDING'
                        CHECK (status IN ('PENDING','APPROVED','REJECTED')),
    external_id       UUID NOT NULL UNIQUE,
    CHECK ((status = 'APPROVED' AND approved_at IS NOT NULL)
        OR (status = 'REJECTED' AND rejected_at IS NOT NULL)
        OR (status = 'PENDING'))
);

CREATE INDEX ix_to_approvals_to ON transfer_order_approvals(to_id);
CREATE INDEX ix_to_approvals_pending ON transfer_order_approvals(status, submitted_at)
    WHERE status = 'PENDING';

ALTER TABLE pick_tasks
    ALTER COLUMN so_id DROP NOT NULL,
    ALTER COLUMN so_line_id DROP NOT NULL;

ALTER TABLE pick_tasks
    ADD COLUMN to_id      INT REFERENCES transfer_orders(to_id),
    ADD COLUMN to_line_id INT REFERENCES transfer_order_lines(to_line_id) ON DELETE SET NULL;

CREATE INDEX ix_pick_tasks_to      ON pick_tasks(to_id);
CREATE INDEX ix_pick_tasks_to_line ON pick_tasks(to_line_id);

ALTER TABLE pick_tasks
    ADD CONSTRAINT pick_tasks_target_xor
    CHECK ((so_id IS NOT NULL AND to_id IS NULL)
        OR (so_id IS NULL     AND to_id IS NOT NULL));

INSERT INTO app_settings (key, value)
VALUES ('transfer_order_block_self_approval', 'true')
ON CONFLICT (key) DO NOTHING;

CREATE TABLE user_dashboard_preferences (
    user_id          INT PRIMARY KEY REFERENCES users(user_id) ON DELETE CASCADE,
    chart_order      JSONB NOT NULL DEFAULT '["picking","packing","shipped","received_skus","putaway_skus"]'::jsonb,
    default_range    VARCHAR(16) NOT NULL DEFAULT 'today'
                       CHECK (default_range IN ('today','yesterday','last_7d','last_30d','custom')),
    default_view     VARCHAR(8) NOT NULL DEFAULT 'charts'
                       CHECK (default_view IN ('charts','table')),
    updated_at       TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE dockd_idempotency (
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

CREATE INDEX dockd_idempotency_prune ON dockd_idempotency(created_at);

CREATE TABLE IF NOT EXISTS user_page_permissions (
    user_id     INT          NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    page_key    VARCHAR(64)  NOT NULL,
    granted_at  TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    granted_by  INT          REFERENCES users(user_id) ON DELETE SET NULL,
    PRIMARY KEY (user_id, page_key)
);

CREATE INDEX IF NOT EXISTS ix_user_page_permissions_user
    ON user_page_permissions(user_id);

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

ALTER TABLE purchase_orders
    ADD COLUMN IF NOT EXISTS order_type VARCHAR(4)
    CHECK (order_type IS NULL OR order_type IN ('PM11', 'PM12'));
CREATE INDEX IF NOT EXISTS ix_purchase_orders_order_type
    ON purchase_orders(order_type) WHERE order_type IS NOT NULL;

ALTER TABLE users ADD COLUMN IF NOT EXISTS badge_uid VARCHAR(64);
CREATE UNIQUE INDEX IF NOT EXISTS uq_users_badge_uid
    ON users(badge_uid) WHERE badge_uid IS NOT NULL;

ALTER TABLE bins
    ADD COLUMN IF NOT EXISTS capacity_units INT
    CHECK (capacity_units IS NULL OR capacity_units > 0);
ALTER TABLE bins
    ADD COLUMN IF NOT EXISTS size_class VARCHAR(20)
    CHECK (size_class IS NULL OR size_class IN ('PEQUENO', 'GRANDE'));
ALTER TABLE items
    ADD COLUMN IF NOT EXISTS size_class VARCHAR(20)
    CHECK (size_class IS NULL OR size_class IN ('PEQUENO', 'GRANDE'));

ALTER TABLE items ADD COLUMN IF NOT EXISTS compat_group VARCHAR(50);

CREATE TABLE IF NOT EXISTS withdrawals (
    withdrawal_id        SERIAL PRIMARY KEY,
    warehouse_id         INT NOT NULL REFERENCES warehouses(warehouse_id),
    po_id                INT NOT NULL REFERENCES purchase_orders(po_id),
    status               VARCHAR(20) NOT NULL DEFAULT 'REQUESTED'
        CHECK (status IN ('REQUESTED', 'PICKING', 'READY', 'DELIVERED', 'CANCELLED')),
    requested_by         VARCHAR(100) NOT NULL,
    requested_at         TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    requester_note       VARCHAR(500),
    picked_by            VARCHAR(100),
    picking_started_at   TIMESTAMPTZ,
    ready_at             TIMESTAMPTZ,
    delivered_to_user_id INT REFERENCES users(user_id),
    delivered_badge_uid  VARCHAR(64),
    delivered_at         TIMESTAMPTZ,
    confirmed_by         VARCHAR(100),
    cancelled_by         VARCHAR(100),
    cancelled_at         TIMESTAMPTZ,
    cancel_reason        VARCHAR(500)
);
CREATE INDEX IF NOT EXISTS ix_withdrawals_wh_status ON withdrawals(warehouse_id, status);
CREATE INDEX IF NOT EXISTS ix_withdrawals_po ON withdrawals(po_id);

CREATE TABLE IF NOT EXISTS withdrawal_lines (
    withdrawal_line_id SERIAL PRIMARY KEY,
    withdrawal_id      INT NOT NULL REFERENCES withdrawals(withdrawal_id) ON DELETE CASCADE,
    inventory_id       INT NOT NULL REFERENCES inventory(inventory_id),
    item_id            INT NOT NULL REFERENCES items(item_id),
    bin_id             INT NOT NULL REFERENCES bins(bin_id),
    lot_number         VARCHAR(50),
    quantity           INT NOT NULL CHECK (quantity > 0)
);
CREATE INDEX IF NOT EXISTS ix_withdrawal_lines_withdrawal ON withdrawal_lines(withdrawal_id);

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

ALTER TABLE users ADD COLUMN IF NOT EXISTS email VARCHAR(254);
CREATE UNIQUE INDEX IF NOT EXISTS uq_users_email
    ON users (LOWER(email)) WHERE email IS NOT NULL;

CREATE TABLE IF NOT EXISTS sea_notifications (
    notification_id SERIAL PRIMARY KEY,
    warehouse_id    INT NOT NULL REFERENCES warehouses(warehouse_id),
    kind            VARCHAR(30) NOT NULL
        CHECK (kind IN ('RETIRADA_SOLICITADA', 'RECEBIMENTO', 'ARMAZENAGEM_CONCLUIDA')),
    title           VARCHAR(200) NOT NULL,
    message         VARCHAR(1000) NOT NULL,
    ot              VARCHAR(50),
    created_by      VARCHAR(100),
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),

    email_status    VARCHAR(20) NOT NULL DEFAULT 'PENDENTE'
        CHECK (email_status IN ('PENDENTE', 'ENVIADO', 'SEM_DESTINATARIO',
                                'NAO_CONFIGURADO', 'FALHA')),
    email_sent_at   TIMESTAMPTZ,
    email_error     VARCHAR(500)
);
CREATE INDEX IF NOT EXISTS ix_sea_notifications_wh
    ON sea_notifications (warehouse_id, notification_id DESC);

CREATE TABLE IF NOT EXISTS sap_orders (
    order_number VARCHAR(40) PRIMARY KEY,
    order_type   VARCHAR(4) NOT NULL CHECK (order_type IN ('PM11', 'PM12')),
    description  VARCHAR(200),
    updated_at   TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS sap_materials (
    material_code VARCHAR(50) PRIMARY KEY,
    description   VARCHAR(200) NOT NULL,
    uom           VARCHAR(10),
    updated_at    TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS sap_reservations (
    ot_number          VARCHAR(50) PRIMARY KEY,
    reservation_number VARCHAR(40),
    requester_name     VARCHAR(120),
    needed_date        DATE,
    department         VARCHAR(60),
    pickup_location    VARCHAR(120),
    unload_location    VARCHAR(120),
    updated_at         TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS sap_reservation_items (
    reservation_item_id SERIAL PRIMARY KEY,
    ot_number     VARCHAR(50) NOT NULL REFERENCES sap_reservations(ot_number) ON DELETE CASCADE,
    order_number  VARCHAR(40) NOT NULL REFERENCES sap_orders(order_number),
    material_code VARCHAR(50) NOT NULL REFERENCES sap_materials(material_code),
    quantity      INT NOT NULL CHECK (quantity > 0),
    uom           VARCHAR(10),
    UNIQUE (ot_number, material_code)
);
CREATE INDEX IF NOT EXISTS ix_sap_reservation_items_order
    ON sap_reservation_items(order_number);

ALTER TABLE purchase_order_lines
    ADD COLUMN IF NOT EXISTS service_order_number VARCHAR(40),
    ADD COLUMN IF NOT EXISTS service_order_type   VARCHAR(4)
        CHECK (service_order_type IS NULL OR service_order_type IN ('PM11', 'PM12'));

ALTER TABLE users ADD COLUMN IF NOT EXISTS notifications_cleared_id INT NOT NULL DEFAULT 0;

ALTER TABLE items ADD COLUMN IF NOT EXISTS pack_weight_kg INT
    CHECK (pack_weight_kg IS NULL OR pack_weight_kg > 0);

ALTER TABLE sap_materials ADD COLUMN IF NOT EXISTS pack_weight_kg INT
    CHECK (pack_weight_kg IS NULL OR pack_weight_kg > 0);

UPDATE bins SET size_class = 'GRANDE'
WHERE bin_type NOT IN ('Staging', 'PickableStaging')
  AND size_class IS DISTINCT FROM 'GRANDE';

CREATE TABLE IF NOT EXISTS sea_push_tokens (
    token      VARCHAR(200) PRIMARY KEY,
    user_id    INT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS ix_sea_push_tokens_user ON sea_push_tokens(user_id);

UPDATE bins SET size_class = NULL, capacity_units = NULL
WHERE size_class IS NOT NULL OR capacity_units IS NOT NULL;

ALTER TABLE users ADD COLUMN IF NOT EXISTS photo BYTEA;
ALTER TABLE users ADD COLUMN IF NOT EXISTS photo_mime VARCHAR(20);
ALTER TABLE users ADD COLUMN IF NOT EXISTS photo_updated_at TIMESTAMPTZ;

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'users_photo_valid') THEN
        ALTER TABLE users ADD CONSTRAINT users_photo_valid CHECK (
            (photo IS NULL AND photo_mime IS NULL)
            OR (photo IS NOT NULL AND octet_length(photo) <= 1048576
                AND photo_mime IN ('image/jpeg', 'image/png', 'image/webp'))
        );
    END IF;
END $$;

ALTER TABLE users ADD COLUMN IF NOT EXISTS web_login_approval BOOLEAN NOT NULL DEFAULT FALSE;

ALTER TABLE sea_push_tokens ADD COLUMN IF NOT EXISTS secure_lock BOOLEAN NOT NULL DEFAULT FALSE;
ALTER TABLE sea_push_tokens ADD COLUMN IF NOT EXISTS signed_in BOOLEAN NOT NULL DEFAULT TRUE;
ALTER TABLE sea_push_tokens ADD COLUMN IF NOT EXISTS device_name VARCHAR(100);

CREATE TABLE IF NOT EXISTS sea_login_challenges (
    challenge_id  UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id       INT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    poll_hash     CHAR(64) NOT NULL,
    status        VARCHAR(10) NOT NULL DEFAULT 'PENDING'
                  CHECK (status IN ('PENDING', 'APPROVED', 'DENIED', 'USED')),
    client_ip     VARCHAR(64),
    user_agent    VARCHAR(300),
    created_at    TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    expires_at    TIMESTAMPTZ NOT NULL,
    decided_at    TIMESTAMPTZ
);
CREATE INDEX IF NOT EXISTS ix_sea_login_challenges_user
    ON sea_login_challenges(user_id, status, expires_at);
CREATE TABLE IF NOT EXISTS sea_sessions (
    jti           UUID PRIMARY KEY,
    user_id       INT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    client_ip     VARCHAR(64),
    user_agent    VARCHAR(300),
    created_at    TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    last_seen_at  TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    expires_at    TIMESTAMPTZ NOT NULL,
    ended_at      TIMESTAMPTZ,
    end_reason    VARCHAR(20)
                  CHECK (end_reason IN ('LOGOUT', 'IDLE', 'REFRESH'))
);
CREATE INDEX IF NOT EXISTS ix_sea_sessions_user ON sea_sessions(user_id);
CREATE INDEX IF NOT EXISTS ix_sea_sessions_expires ON sea_sessions(expires_at);
ALTER TABLE users ADD COLUMN IF NOT EXISTS movements_cleared_at TIMESTAMPTZ;
ALTER TABLE sea_login_challenges ADD COLUMN IF NOT EXISTS purpose VARCHAR(20)
    CHECK (purpose IS NULL OR purpose IN ('recebimento', 'armazenagem', 'retirada'));
ALTER TABLE sea_login_challenges ADD COLUMN IF NOT EXISTS session_jti UUID;

CREATE TABLE IF NOT EXISTS sea_step_up (
    jti           UUID NOT NULL REFERENCES sea_sessions(jti) ON DELETE CASCADE,
    purpose       VARCHAR(20) NOT NULL
                  CHECK (purpose IN ('recebimento', 'armazenagem', 'retirada')),
    granted_at    TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    last_used_at  TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (jti, purpose)
);
ALTER TABLE withdrawals DROP CONSTRAINT IF EXISTS withdrawals_status_check;
ALTER TABLE withdrawals ADD CONSTRAINT withdrawals_status_check
    CHECK (status IN ('REQUESTED', 'APPROVED', 'PICKING', 'READY', 'DELIVERED',
                      'REJECTED', 'CANCELLED'));
ALTER TABLE withdrawals ADD COLUMN IF NOT EXISTS evaluated_by VARCHAR(100);
ALTER TABLE withdrawals ADD COLUMN IF NOT EXISTS evaluated_at TIMESTAMPTZ;
ALTER TABLE withdrawals ADD COLUMN IF NOT EXISTS evaluation_note VARCHAR(500);

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'sea_notifications_kind_check' AND pg_get_constraintdef(oid) LIKE '%''RETIRADA_APROVADA''%') THEN
        ALTER TABLE sea_notifications DROP CONSTRAINT IF EXISTS sea_notifications_kind_check;
        ALTER TABLE sea_notifications ADD CONSTRAINT sea_notifications_kind_check
            CHECK (kind IN ('RETIRADA_SOLICITADA', 'RETIRADA_APROVADA', 'RECEBIMENTO', 'ARMAZENAGEM_CONCLUIDA'));
    END IF;
END $$;

ALTER TABLE sap_reservation_items ADD COLUMN IF NOT EXISTS lot_number VARCHAR(50);

ALTER TABLE withdrawals ADD COLUMN IF NOT EXISTS requester_email VARCHAR(254);
ALTER TABLE sea_notifications ADD COLUMN IF NOT EXISTS withdrawal_id INT;
CREATE INDEX IF NOT EXISTS ix_sea_notifications_withdrawal
    ON sea_notifications(withdrawal_id) WHERE withdrawal_id IS NOT NULL;

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'sea_notifications_kind_check' AND pg_get_constraintdef(oid) LIKE '%''RETIRADA_CANCELADA''%') THEN
        ALTER TABLE sea_notifications DROP CONSTRAINT IF EXISTS sea_notifications_kind_check;
        ALTER TABLE sea_notifications ADD CONSTRAINT sea_notifications_kind_check
            CHECK (kind IN ('RETIRADA_SOLICITADA', 'RETIRADA_APROVADA', 'RETIRADA_CANCELADA', 'RECEBIMENTO', 'ARMAZENAGEM_CONCLUIDA'));
    END IF;
END $$;

ALTER TABLE withdrawals ADD COLUMN IF NOT EXISTS delivered_to_name VARCHAR(200);
ALTER TABLE withdrawals DROP CONSTRAINT IF EXISTS withdrawals_delivered_to_user_id_fkey;
ALTER TABLE withdrawals ADD CONSTRAINT withdrawals_delivered_to_user_id_fkey
    FOREIGN KEY (delivered_to_user_id) REFERENCES users(user_id) ON DELETE SET NULL;
ALTER TABLE webhook_subscriptions_tombstones
    DROP CONSTRAINT IF EXISTS webhook_subscriptions_tombstones_deleted_by_fkey;
ALTER TABLE webhook_subscriptions_tombstones ADD CONSTRAINT webhook_subscriptions_tombstones_deleted_by_fkey
    FOREIGN KEY (deleted_by) REFERENCES users(user_id) ON DELETE SET NULL;
ALTER TABLE webhook_subscriptions_tombstones
    DROP CONSTRAINT IF EXISTS webhook_subscriptions_tombstones_acknowledged_by_fkey;
ALTER TABLE webhook_subscriptions_tombstones ADD CONSTRAINT webhook_subscriptions_tombstones_acknowledged_by_fkey
    FOREIGN KEY (acknowledged_by) REFERENCES users(user_id) ON DELETE SET NULL;

ALTER TABLE sea_login_challenges DROP CONSTRAINT IF EXISTS sea_login_challenges_purpose_check;
ALTER TABLE sea_login_challenges ADD CONSTRAINT sea_login_challenges_purpose_check
    CHECK (purpose IS NULL OR purpose IN ('recebimento', 'armazenagem', 'retirada', 'exclusao-usuario'));
ALTER TABLE sea_step_up DROP CONSTRAINT IF EXISTS sea_step_up_purpose_check;
ALTER TABLE sea_step_up ADD CONSTRAINT sea_step_up_purpose_check
    CHECK (purpose IN ('recebimento', 'armazenagem', 'retirada', 'exclusao-usuario'));

DROP INDEX IF EXISTS ix_items_upc;
DROP INDEX IF EXISTS ix_items_mpn;
ALTER TABLE items DROP COLUMN IF EXISTS upc, DROP COLUMN IF EXISTS mpn;

CREATE INDEX IF NOT EXISTS ix_inventory_lot ON inventory (lot_number, item_id);

ALTER TABLE sea_login_challenges DROP CONSTRAINT IF EXISTS sea_login_challenges_purpose_check;
ALTER TABLE sea_login_challenges ADD CONSTRAINT sea_login_challenges_purpose_check
    CHECK (purpose IS NULL OR purpose IN ('recebimento', 'armazenagem', 'retirada', 'exclusao-usuario',
                                          'historico', 'aprovacao-retirada'));
ALTER TABLE sea_step_up DROP CONSTRAINT IF EXISTS sea_step_up_purpose_check;
ALTER TABLE sea_step_up ADD CONSTRAINT sea_step_up_purpose_check
    CHECK (purpose IN ('recebimento', 'armazenagem', 'retirada', 'exclusao-usuario',
                       'historico', 'aprovacao-retirada'));

ALTER TABLE sea_login_challenges DROP CONSTRAINT IF EXISTS sea_login_challenges_purpose_check;
ALTER TABLE sea_login_challenges ADD CONSTRAINT sea_login_challenges_purpose_check
    CHECK (purpose IS NULL OR purpose IN ('recebimento', 'armazenagem', 'retirada', 'exclusao-usuario',
                                          'historico', 'aprovacao-retirada', 'alteracao'));
ALTER TABLE sea_step_up DROP CONSTRAINT IF EXISTS sea_step_up_purpose_check;
ALTER TABLE sea_step_up ADD CONSTRAINT sea_step_up_purpose_check
    CHECK (purpose IN ('recebimento', 'armazenagem', 'retirada', 'exclusao-usuario',
                       'historico', 'aprovacao-retirada', 'alteracao'));

ALTER TABLE sea_sessions ADD COLUMN IF NOT EXISTS channel VARCHAR(10)
    CHECK (channel IS NULL OR channel IN ('cookie', 'header'));

ALTER TABLE sap_materials
    ADD COLUMN IF NOT EXISTS destino VARCHAR(20) NOT NULL DEFAULT 'ORDEM'
        CHECK (destino IN ('ORDEM', 'SALA_EPI', 'FERRAMENTARIA')),
    ADD COLUMN IF NOT EXISTS tipo_material VARCHAR(20)
        CHECK (tipo_material IS NULL
               OR tipo_material IN ('EPI', 'INSUMO', 'CONSUMIVEL', 'FERRAMENTA'));
ALTER TABLE items
    ADD COLUMN IF NOT EXISTS destino VARCHAR(20) NOT NULL DEFAULT 'ORDEM'
        CHECK (destino IN ('ORDEM', 'SALA_EPI', 'FERRAMENTARIA')),
    ADD COLUMN IF NOT EXISTS tipo_material VARCHAR(20)
        CHECK (tipo_material IS NULL
               OR tipo_material IN ('EPI', 'INSUMO', 'CONSUMIVEL', 'FERRAMENTA'));
ALTER TABLE sap_materials ADD CONSTRAINT ck_sap_materials_tipo_destino
    CHECK ((destino = 'ORDEM') = (tipo_material IS NULL));
ALTER TABLE items ADD CONSTRAINT ck_items_tipo_destino
    CHECK ((destino = 'ORDEM') = (tipo_material IS NULL));
ALTER TABLE warehouses
    ADD COLUMN IF NOT EXISTS destino VARCHAR(20) NOT NULL DEFAULT 'ORDEM'
        CHECK (destino IN ('ORDEM', 'SALA_EPI', 'FERRAMENTARIA'));
ALTER TABLE purchase_orders
    ADD COLUMN IF NOT EXISTS sea_document VARCHAR(2)
        CHECK (sea_document IS NULL OR sea_document IN ('OT', 'RC'));
CREATE INDEX IF NOT EXISTS ix_purchase_orders_sea_document
    ON purchase_orders(sea_document) WHERE sea_document IS NOT NULL;
ALTER TABLE sap_reservation_items ALTER COLUMN order_number DROP NOT NULL;

ALTER TABLE sap_materials
    ADD COLUMN IF NOT EXISTS criticidade VARCHAR(10)
        CHECK (criticidade IS NULL OR criticidade IN ('ALTA', 'MEDIA', 'BAIXA')),
    ADD COLUMN IF NOT EXISTS estoque_minimo INT
        CHECK (estoque_minimo IS NULL OR estoque_minimo >= 0),
    ADD COLUMN IF NOT EXISTS ponto_reposicao INT
        CHECK (ponto_reposicao IS NULL OR ponto_reposicao >= 0),
    ADD COLUMN IF NOT EXISTS mrp VARCHAR(20),
    ADD COLUMN IF NOT EXISTS valor_unitario NUMERIC(14, 2)
        CHECK (valor_unitario IS NULL OR valor_unitario >= 0),
    ADD COLUMN IF NOT EXISTS contrato VARCHAR(40),
    ADD COLUMN IF NOT EXISTS item_contrato VARCHAR(20);
CREATE INDEX IF NOT EXISTS ix_sap_materials_destino ON sap_materials (destino);

ALTER TABLE sap_materials DROP CONSTRAINT IF EXISTS sap_materials_criticidade_check;
ALTER TABLE sap_materials ALTER COLUMN criticidade TYPE VARCHAR(20);
ALTER TABLE sap_materials ADD COLUMN IF NOT EXISTS status_material VARCHAR(10);
CREATE TABLE IF NOT EXISTS sea_funcionarios (
    matricula     VARCHAR(20) PRIMARY KEY,
    nome          VARCHAR(120) NOT NULL,
    coordenacao   VARCHAR(120),
    centro_custo  VARCHAR(40),
    ativo         BOOLEAN NOT NULL DEFAULT TRUE,
    atualizado_em TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS ix_sea_funcionarios_nome ON sea_funcionarios (LOWER(nome));

CREATE TABLE IF NOT EXISTS sea_area_saidas (
    saida_id      SERIAL PRIMARY KEY,
    warehouse_id  INT NOT NULL REFERENCES warehouses(warehouse_id),
    matricula     VARCHAR(20) NOT NULL,
    funcionario   VARCHAR(120) NOT NULL,
    coordenacao   VARCHAR(120),
    centro_custo  VARCHAR(40),
    obs           VARCHAR(500),
    responsavel   VARCHAR(120) NOT NULL,
    origem        VARCHAR(10) NOT NULL DEFAULT 'SEA' CHECK (origem IN ('SEA', 'PLANILHA')),
    data_saida    DATE NOT NULL,
    registrada_em TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS ix_sea_area_saidas_wh_data
    ON sea_area_saidas (warehouse_id, data_saida DESC, saida_id DESC);
CREATE INDEX IF NOT EXISTS ix_sea_area_saidas_matricula ON sea_area_saidas (matricula);

CREATE TABLE IF NOT EXISTS sea_area_saida_linhas (
    linha_id       SERIAL PRIMARY KEY,
    saida_id       INT NOT NULL REFERENCES sea_area_saidas(saida_id) ON DELETE CASCADE,
    material_code  VARCHAR(50) NOT NULL,
    descricao      VARCHAR(200) NOT NULL,
    item_id        INT REFERENCES items(item_id),
    quantidade     INT NOT NULL CHECK (quantidade > 0),
    custo_unitario NUMERIC(14, 2),
    custo_bruto    NUMERIC(16, 2),

    origem_hash    VARCHAR(64) UNIQUE
);
CREATE INDEX IF NOT EXISTS ix_sea_area_saida_linhas_saida ON sea_area_saida_linhas (saida_id);
CREATE INDEX IF NOT EXISTS ix_sea_area_saida_linhas_material
    ON sea_area_saida_linhas (material_code);

CREATE TABLE IF NOT EXISTS sea_area_saida_baixas (
    baixa_id     SERIAL PRIMARY KEY,
    linha_id     INT NOT NULL REFERENCES sea_area_saida_linhas(linha_id) ON DELETE CASCADE,
    inventory_id INT NOT NULL REFERENCES inventory(inventory_id),
    bin_id       INT NOT NULL REFERENCES bins(bin_id),
    lot_number   VARCHAR(50),
    quantidade   INT NOT NULL CHECK (quantidade > 0)
);
CREATE INDEX IF NOT EXISTS ix_sea_area_saida_baixas_linha ON sea_area_saida_baixas (linha_id);

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'sea_login_challenges_purpose_check' AND pg_get_constraintdef(oid) LIKE '%''saida-area''%') THEN
        ALTER TABLE sea_login_challenges DROP CONSTRAINT IF EXISTS sea_login_challenges_purpose_check;
        ALTER TABLE sea_login_challenges ADD CONSTRAINT sea_login_challenges_purpose_check CHECK (purpose IS NULL OR purpose IN ('recebimento', 'armazenagem', 'retirada', 'exclusao-usuario', 'historico', 'aprovacao-retirada', 'alteracao', 'saida-area'));
    END IF;
END $$;
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'sea_step_up_purpose_check' AND pg_get_constraintdef(oid) LIKE '%''saida-area''%') THEN
        ALTER TABLE sea_step_up DROP CONSTRAINT IF EXISTS sea_step_up_purpose_check;
        ALTER TABLE sea_step_up ADD CONSTRAINT sea_step_up_purpose_check CHECK (purpose IN ('recebimento', 'armazenagem', 'retirada', 'exclusao-usuario', 'historico', 'aprovacao-retirada', 'alteracao', 'saida-area'));
    END IF;
END $$;

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM information_schema.columns
                   WHERE table_name = 'users' AND column_name = 'notifications_seen_id') THEN
        ALTER TABLE users ADD COLUMN notifications_seen_id INT NOT NULL DEFAULT 0;
        UPDATE users SET notifications_seen_id =
            (SELECT COALESCE(MAX(notification_id), 0) FROM sea_notifications);
    END IF;
END $$;
ALTER TABLE users ADD COLUMN IF NOT EXISTS ui_prefs JSONB NOT NULL DEFAULT '{}'::jsonb;

CREATE TABLE IF NOT EXISTS sea_material_photos (
    material_code VARCHAR(50) PRIMARY KEY,
    photo         BYTEA NOT NULL,
    photo_mime    VARCHAR(20) NOT NULL,
    updated_at    TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_by    VARCHAR(100)
);

CREATE TABLE IF NOT EXISTS sea_emprestimos (
    emprestimo_id  SERIAL PRIMARY KEY,
    warehouse_id   INT NOT NULL REFERENCES warehouses(warehouse_id),
    matricula      VARCHAR(20) NOT NULL,
    funcionario    VARCHAR(120) NOT NULL,
    coordenacao    VARCHAR(120),
    centro_custo   VARCHAR(40),
    material_code  VARCHAR(50) NOT NULL,
    descricao      VARCHAR(200) NOT NULL,
    item_id        INT NOT NULL REFERENCES items(item_id),
    quantidade     INT NOT NULL CHECK (quantidade > 0),
    prazo          DATE NOT NULL,
    obs            VARCHAR(500),
    emprestado_por VARCHAR(120) NOT NULL,
    emprestado_em  TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    devolvido_em   TIMESTAMPTZ,
    recebido_por   VARCHAR(120),
    obs_devolucao  VARCHAR(500)
);
CREATE INDEX IF NOT EXISTS ix_sea_emprestimos_abertos
    ON sea_emprestimos (warehouse_id, prazo) WHERE devolvido_em IS NULL;
CREATE INDEX IF NOT EXISTS ix_sea_emprestimos_wh_data
    ON sea_emprestimos (warehouse_id, emprestado_em DESC);

CREATE TABLE IF NOT EXISTS sea_emprestimo_baixas (
    emprestimo_id INT NOT NULL REFERENCES sea_emprestimos(emprestimo_id) ON DELETE CASCADE,
    bin_id        INT NOT NULL REFERENCES bins(bin_id),
    lot_number    VARCHAR(50),
    quantidade    INT NOT NULL CHECK (quantidade > 0)
);
CREATE INDEX IF NOT EXISTS ix_sea_emprestimo_baixas ON sea_emprestimo_baixas (emprestimo_id);

CREATE TABLE IF NOT EXISTS sea_tipos_material (
    codigo      VARCHAR(20) PRIMARY KEY CHECK (codigo ~ '^[A-Z][A-Z0-9_]{1,19}$'),
    nome        VARCHAR(40) NOT NULL,
    criado_em   TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    criado_por  VARCHAR(100)
);
CREATE UNIQUE INDEX IF NOT EXISTS ux_sea_tipos_material_nome ON sea_tipos_material (LOWER(nome));
INSERT INTO sea_tipos_material (codigo, nome)
VALUES ('EPI', 'EPI'), ('INSUMO', 'Insumo'), ('CONSUMIVEL', 'Consumível'),
       ('FERRAMENTA', 'Ferramenta')
ON CONFLICT (codigo) DO NOTHING;

CREATE TABLE IF NOT EXISTS sea_area_tipos (
    codigo      VARCHAR(20) PRIMARY KEY CHECK (codigo ~ '^[A-Z][A-Z0-9_]{1,19}$'),
    nome        VARCHAR(60) NOT NULL,
    criado_em   TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    criado_por  VARCHAR(100)
);
CREATE UNIQUE INDEX IF NOT EXISTS ux_sea_area_tipos_nome ON sea_area_tipos (LOWER(nome));
INSERT INTO sea_area_tipos (codigo, nome)
VALUES ('ORDEM', 'Ordem'), ('SALA_EPI', 'Sala de EPI'), ('FERRAMENTARIA', 'Ferramentaria')
ON CONFLICT (codigo) DO NOTHING;

CREATE TABLE IF NOT EXISTS sea_area_tipo_materiais (
    area    VARCHAR(20) NOT NULL REFERENCES sea_area_tipos (codigo) ON DELETE CASCADE,
    tipo    VARCHAR(20) NOT NULL REFERENCES sea_tipos_material (codigo),
    posicao SMALLINT NOT NULL DEFAULT 0,
    PRIMARY KEY (area, tipo)
);
INSERT INTO sea_area_tipo_materiais (area, tipo, posicao)
VALUES ('SALA_EPI', 'EPI', 0), ('SALA_EPI', 'INSUMO', 1), ('SALA_EPI', 'CONSUMIVEL', 2),
       ('FERRAMENTARIA', 'FERRAMENTA', 0), ('FERRAMENTARIA', 'INSUMO', 1),
       ('FERRAMENTARIA', 'CONSUMIVEL', 2)
ON CONFLICT (area, tipo) DO NOTHING;

ALTER TABLE warehouses DROP CONSTRAINT IF EXISTS warehouses_destino_check;
ALTER TABLE items DROP CONSTRAINT IF EXISTS items_destino_check;
ALTER TABLE items DROP CONSTRAINT IF EXISTS items_tipo_material_check;
ALTER TABLE sap_materials DROP CONSTRAINT IF EXISTS sap_materials_destino_check;
ALTER TABLE sap_materials DROP CONSTRAINT IF EXISTS sap_materials_tipo_material_check;

DO $$
DECLARE
    fk RECORD;
BEGIN
    FOR fk IN
        SELECT * FROM (VALUES
            ('warehouses', 'fk_warehouses_destino', 'destino', 'sea_area_tipos'),
            ('items', 'fk_items_destino', 'destino', 'sea_area_tipos'),
            ('items', 'fk_items_tipo_material', 'tipo_material', 'sea_tipos_material'),
            ('sap_materials', 'fk_sap_materials_destino', 'destino', 'sea_area_tipos'),
            ('sap_materials', 'fk_sap_materials_tipo_material', 'tipo_material',
             'sea_tipos_material')
        ) AS t(tbl, name, col, ref)
    LOOP
        IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = fk.name) THEN
            EXECUTE format('ALTER TABLE %I ADD CONSTRAINT %I FOREIGN KEY (%I) REFERENCES %I (codigo)',
                           fk.tbl, fk.name, fk.col, fk.ref);
        END IF;
    END LOOP;
END $$;

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'sea_login_challenges_purpose_check' AND pg_get_constraintdef(oid) LIKE '%''exportacao''%') THEN
        ALTER TABLE sea_login_challenges DROP CONSTRAINT IF EXISTS sea_login_challenges_purpose_check;
        ALTER TABLE sea_login_challenges ADD CONSTRAINT sea_login_challenges_purpose_check CHECK (purpose IS NULL OR purpose IN ('recebimento', 'armazenagem', 'retirada', 'exclusao-usuario', 'historico', 'aprovacao-retirada', 'alteracao', 'saida-area', 'exportacao'));
    END IF;
END $$;
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'sea_step_up_purpose_check' AND pg_get_constraintdef(oid) LIKE '%''exportacao''%') THEN
        ALTER TABLE sea_step_up DROP CONSTRAINT IF EXISTS sea_step_up_purpose_check;
        ALTER TABLE sea_step_up ADD CONSTRAINT sea_step_up_purpose_check CHECK (purpose IN ('recebimento', 'armazenagem', 'retirada', 'exclusao-usuario', 'historico', 'aprovacao-retirada', 'alteracao', 'saida-area', 'exportacao'));
    END IF;
END $$;

ALTER TABLE sea_notifications ADD COLUMN IF NOT EXISTS details JSONB;

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'sea_notifications_kind_check' AND pg_get_constraintdef(oid) LIKE '%''RETIRADA_ENTREGUE''%') THEN
        ALTER TABLE sea_notifications DROP CONSTRAINT IF EXISTS sea_notifications_kind_check;
        ALTER TABLE sea_notifications ADD CONSTRAINT sea_notifications_kind_check
            CHECK (kind IN ('RETIRADA_SOLICITADA', 'RETIRADA_APROVADA', 'RETIRADA_CANCELADA', 'RETIRADA_ENTREGUE', 'RECEBIMENTO', 'ARMAZENAGEM_CONCLUIDA'));
    END IF;
END $$;

CREATE TABLE IF NOT EXISTS sap_order_components (
    order_number      VARCHAR(20) NOT NULL,
    operation         VARCHAR(10) NOT NULL DEFAULT '',
    component         VARCHAR(10) NOT NULL DEFAULT '',
    reservation       VARCHAR(20),
    reservation_item  VARCHAR(10),
    material_code     VARCHAR(50),
    description       VARCHAR(200),
    quantity          NUMERIC(15, 3),
    uom               VARCHAR(10),
    plant             VARCHAR(10),
    storage_location  VARCHAR(10),
    requirement_date  DATE,
    finally_issued    BOOLEAN NOT NULL DEFAULT FALSE,
    synced_at         TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (order_number, operation, component)
);
CREATE INDEX IF NOT EXISTS ix_sap_order_components_reservation
    ON sap_order_components (reservation) WHERE reservation IS NOT NULL;
CREATE INDEX IF NOT EXISTS ix_sap_order_components_material
    ON sap_order_components (material_code);

ALTER TABLE users ADD COLUMN IF NOT EXISTS auth_source VARCHAR(10) NOT NULL DEFAULT 'LOCAL';
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'ck_users_auth_source') THEN
        ALTER TABLE users ADD CONSTRAINT ck_users_auth_source
            CHECK (auth_source IN ('LOCAL', 'AD'));
    END IF;
END $$;
