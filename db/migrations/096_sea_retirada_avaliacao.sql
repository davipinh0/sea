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

INSERT INTO user_page_permissions (user_id, page_key)
SELECT user_id, 'retirada-fazer' FROM user_page_permissions WHERE page_key = 'retirada'
ON CONFLICT DO NOTHING;
