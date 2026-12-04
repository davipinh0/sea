ALTER TABLE sap_materials DROP CONSTRAINT IF EXISTS sap_materials_criticidade_check;
ALTER TABLE sap_materials ALTER COLUMN criticidade TYPE VARCHAR(20);
ALTER TABLE sap_materials ADD COLUMN IF NOT EXISTS status_material VARCHAR(10);

UPDATE items SET destino = 'SALA_EPI', tipo_material = 'EPI'
WHERE destino = 'ORDEM' AND UPPER(TRIM(category)) = 'EPI';
UPDATE sap_materials m SET destino = i.destino, tipo_material = i.tipo_material
FROM items i
WHERE i.sku = m.material_code AND i.destino = 'SALA_EPI' AND m.destino = 'ORDEM';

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
