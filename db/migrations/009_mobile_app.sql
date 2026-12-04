ALTER TABLE users ADD COLUMN allowed_functions TEXT[] DEFAULT '{}';

CREATE TABLE app_settings (
    id SERIAL PRIMARY KEY,
    key VARCHAR(100) UNIQUE NOT NULL,
    value TEXT NOT NULL,
    updated_at TIMESTAMPTZ DEFAULT NOW()
);

INSERT INTO app_settings (key, value) VALUES ('session_timeout_hours', '8');
