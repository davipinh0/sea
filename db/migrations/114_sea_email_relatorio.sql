ALTER TABLE sea_notifications ADD COLUMN IF NOT EXISTS details JSONB;

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'sea_notifications_kind_check' AND pg_get_constraintdef(oid) LIKE '%''RETIRADA_ENTREGUE''%') THEN
        ALTER TABLE sea_notifications DROP CONSTRAINT IF EXISTS sea_notifications_kind_check;
        ALTER TABLE sea_notifications ADD CONSTRAINT sea_notifications_kind_check
            CHECK (kind IN ('RETIRADA_SOLICITADA', 'RETIRADA_APROVADA', 'RETIRADA_CANCELADA', 'RETIRADA_ENTREGUE', 'RECEBIMENTO', 'ARMAZENAGEM_CONCLUIDA'));
    END IF;
END $$;
