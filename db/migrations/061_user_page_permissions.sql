CREATE TABLE IF NOT EXISTS user_page_permissions (
    user_id     INT          NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    page_key    VARCHAR(64)  NOT NULL,
    granted_at  TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    granted_by  INT          REFERENCES users(user_id) ON DELETE SET NULL,
    PRIMARY KEY (user_id, page_key)
);

CREATE INDEX IF NOT EXISTS ix_user_page_permissions_user
    ON user_page_permissions(user_id);
