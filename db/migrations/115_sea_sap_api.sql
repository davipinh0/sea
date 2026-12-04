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
