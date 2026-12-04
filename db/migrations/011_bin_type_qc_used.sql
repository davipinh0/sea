UPDATE bins SET bin_type = 'Staging' WHERE bin_type IN ('RECEIVING', 'INBOUND_STAGING');

UPDATE bins SET bin_type = 'Staging' WHERE bin_type = 'QC';
UPDATE bins SET bin_type = 'Staging' WHERE bin_type = 'STANDARD' AND bin_code LIKE 'QC%';

UPDATE bins SET bin_type = 'Pickable' WHERE bin_type IN ('OUTBOUND_STAGING', 'SHIPPING');
UPDATE bins SET bin_type = 'Pickable' WHERE bin_type = 'STAGING' AND bin_code LIKE 'SHIP%';

UPDATE bins SET bin_type = 'Pickable' WHERE bin_type IN ('PICKING', 'BULK', 'STANDARD');

UPDATE bins SET bin_type = 'Pickable' WHERE bin_type NOT IN ('Staging', 'PickableStaging', 'Pickable');

ALTER TABLE bins DROP CONSTRAINT IF EXISTS bins_bin_type_check;
ALTER TABLE bins ADD CONSTRAINT bins_bin_type_check
  CHECK (bin_type IN ('Staging', 'PickableStaging', 'Pickable'));
