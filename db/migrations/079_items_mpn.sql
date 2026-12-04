SET lock_timeout = '5s';
SET statement_timeout = '120s';

BEGIN;

ALTER TABLE items
    ADD COLUMN IF NOT EXISTS mpn VARCHAR(64);

COMMENT ON COLUMN items.mpn IS
    'Manufacturer part number, sourced from the item master feed. Nullable, not unique; a sibling of upc used for buyer-/receiver-facing identification. (mig 079)';

CREATE INDEX IF NOT EXISTS ix_items_mpn ON items(mpn);

COMMIT;
