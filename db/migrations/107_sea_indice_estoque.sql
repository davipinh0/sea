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
