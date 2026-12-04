CREATE TABLE IF NOT EXISTS sea_material_photos (
    material_code VARCHAR(50) PRIMARY KEY,
    photo         BYTEA NOT NULL,
    photo_mime    VARCHAR(20) NOT NULL,
    updated_at    TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_by    VARCHAR(100)
);
