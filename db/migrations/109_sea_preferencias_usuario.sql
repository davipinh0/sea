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
