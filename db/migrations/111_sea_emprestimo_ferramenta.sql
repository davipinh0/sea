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
