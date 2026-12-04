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
