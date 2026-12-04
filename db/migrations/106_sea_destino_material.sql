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

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'ck_sap_materials_tipo_destino') THEN
        ALTER TABLE sap_materials ADD CONSTRAINT ck_sap_materials_tipo_destino
            CHECK ((destino = 'ORDEM') = (tipo_material IS NULL));
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'ck_items_tipo_destino') THEN
        ALTER TABLE items ADD CONSTRAINT ck_items_tipo_destino
            CHECK ((destino = 'ORDEM') = (tipo_material IS NULL));
    END IF;
END $$;

ALTER TABLE warehouses
    ADD COLUMN IF NOT EXISTS destino VARCHAR(20) NOT NULL DEFAULT 'ORDEM'
        CHECK (destino IN ('ORDEM', 'SALA_EPI', 'FERRAMENTARIA'));

ALTER TABLE purchase_orders
    ADD COLUMN IF NOT EXISTS sea_document VARCHAR(2)
        CHECK (sea_document IS NULL OR sea_document IN ('OT', 'RC'));
UPDATE purchase_orders SET sea_document = 'OT'
WHERE sea_document IS NULL AND order_type IS NOT NULL;
CREATE INDEX IF NOT EXISTS ix_purchase_orders_sea_document
    ON purchase_orders(sea_document) WHERE sea_document IS NOT NULL;

ALTER TABLE sap_reservation_items ALTER COLUMN order_number DROP NOT NULL;

INSERT INTO warehouses (warehouse_code, warehouse_name, address, timezone, destino)
VALUES ('EPI', 'Sala de EPI', 'Oficina Central', 'America/Sao_Paulo', 'SALA_EPI'),
       ('FERR', 'Ferramentaria', 'Oficina Central', 'America/Sao_Paulo', 'FERRAMENTARIA')
ON CONFLICT (warehouse_code) DO NOTHING;

INSERT INTO zones (warehouse_id, zone_code, zone_name, zone_type)
SELECT w.warehouse_id, z.code, z.name, z.type
FROM warehouses w
JOIN (VALUES ('EPI', 'RECEB', 'Área de recebimento', 'RECEIVING'),
             ('EPI', 'ESTQ', 'Sala de EPI', 'STORAGE'),
             ('FERR', 'RECEB', 'Área de recebimento', 'RECEIVING'),
             ('FERR', 'ESTQ', 'Ferramentaria', 'STORAGE')) AS z(wh, code, name, type)
  ON z.wh = w.warehouse_code
WHERE NOT EXISTS (SELECT 1 FROM zones x
                  WHERE x.warehouse_id = w.warehouse_id AND x.zone_code = z.code);

INSERT INTO bins (zone_id, warehouse_id, bin_code, bin_barcode, bin_type, description, external_id)
SELECT z.zone_id, w.warehouse_id, b.code, b.code, b.type, b.description, gen_random_uuid()
FROM warehouses w
JOIN (VALUES ('EPI', 'RECEB', 'EPI-RECEB', 'Staging',
              'Área de recebimento (aguardando armazenagem)'),
             ('EPI', 'ESTQ', 'EPI', 'Pickable', 'Sala de EPI (endereço geral)'),
             ('FERR', 'RECEB', 'FERR-RECEB', 'Staging',
              'Área de recebimento (aguardando armazenagem)'),
             ('FERR', 'ESTQ', 'FERR', 'Pickable', 'Ferramentaria (endereço geral)'))
     AS b(wh, zone, code, type, description) ON b.wh = w.warehouse_code
JOIN zones z ON z.warehouse_id = w.warehouse_id AND z.zone_code = b.zone
WHERE NOT EXISTS (SELECT 1 FROM bins x
                  WHERE x.warehouse_id = w.warehouse_id AND x.bin_code = b.code);
