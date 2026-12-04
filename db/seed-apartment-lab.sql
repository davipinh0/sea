INSERT INTO warehouses (warehouse_code, warehouse_name, address) VALUES
('APT-LAB', 'Apartment Test Lab', '123 Dev Street, Denver, CO'),
('VIRTUAL', 'Virtual Warehouse', 'N/A');

INSERT INTO zones (warehouse_id, zone_code, zone_name, zone_type) VALUES
(1, 'RCV',   'Receiving Area',  'RECEIVING'),
(1, 'PICK',  'Pick Zone',       'PICKING'),
(1, 'BULK',  'Bulk Storage',    'STORAGE'),
(1, 'STAGE', 'Staging Area',    'STAGING'),
(1, 'SHIP',  'Shipping Desk',   'SHIPPING'),
(1, 'QC',    'Quality Control', 'STORAGE');

INSERT INTO bins (zone_id, warehouse_id, bin_code, bin_barcode, bin_type, aisle, row_num, level_num, pick_sequence, putaway_sequence, description, external_id) VALUES

(1, 1, 'RECV-01',  'RECV-01',  'Staging', NULL, NULL, NULL, 0,   0,   'Front Door Left',  gen_random_uuid()),
(1, 1, 'RECV-02',  'RECV-02',  'Staging', NULL, NULL, NULL, 0,   0,   'Front Door Right', gen_random_uuid()),

(2, 1, 'A-01-01',  'A-01-01',  'Pickable', 'A', '01', '01', 100, 100, 'Shelf 1, Left',    gen_random_uuid()),
(2, 1, 'A-01-02',  'A-01-02',  'Pickable', 'A', '01', '02', 200, 200, 'Shelf 1, Center',  gen_random_uuid()),
(2, 1, 'A-01-03',  'A-01-03',  'Pickable', 'A', '01', '03', 300, 300, 'Shelf 1, Right',   gen_random_uuid()),
(2, 1, 'A-02-01',  'A-02-01',  'Pickable', 'A', '02', '01', 400, 400, 'Shelf 2, Right',   gen_random_uuid()),
(2, 1, 'A-02-02',  'A-02-02',  'Pickable', 'A', '02', '02', 500, 500, 'Shelf 2, Center',  gen_random_uuid()),
(2, 1, 'A-02-03',  'A-02-03',  'Pickable', 'A', '02', '03', 600, 600, 'Shelf 2, Left',    gen_random_uuid()),

(2, 1, 'B-01-01',  'B-01-01',  'Pickable', 'B', '01', '01', 700, 700, 'Shelf 3, Left',    gen_random_uuid()),
(2, 1, 'B-01-02',  'B-01-02',  'Pickable', 'B', '01', '02', 800, 800, 'Shelf 3, Center',  gen_random_uuid()),
(2, 1, 'B-01-03',  'B-01-03',  'Pickable', 'B', '01', '03', 900, 900, 'Shelf 3, Right',   gen_random_uuid()),

(3, 1, 'BULK-01',  'BULK-01',  'Pickable', NULL, NULL, NULL, 0, 0, 'Closet / Floor',      gen_random_uuid()),
(3, 1, 'BULK-02',  'BULK-02',  'Pickable', NULL, NULL, NULL, 0, 0, 'Closet / Floor',      gen_random_uuid()),

(4, 1, 'SHIP-01',  'SHIP-01',  'Pickable', NULL, NULL, NULL, 0, 0, 'Desk, Left',          gen_random_uuid()),
(4, 1, 'SHIP-02',  'SHIP-02',  'Pickable', NULL, NULL, NULL, 0, 0, 'Desk, Right',         gen_random_uuid()),

(6, 1, 'QC-01',    'QC-01',    'Staging', NULL, NULL, NULL, 0, 0, 'Small Box on Desk',    gen_random_uuid());

INSERT INTO items (sku, item_name, description, category, weight_lbs, default_bin_id, external_id) VALUES
('TST-001', 'Elk Hair Caddis (Sz 14)',       'Classic dry fly pattern',              'Flies',       0.01, 3,  gen_random_uuid()),
('TST-002', 'Woolly Bugger Black (Sz 8)',     'Versatile streamer pattern',           'Flies',       0.01, 4,  gen_random_uuid()),
('TST-003', 'Adams Dry Fly (Sz 16)',          'All-purpose dry fly',                  'Flies',       0.01, 5,  gen_random_uuid()),
('TST-004', 'Pheasant Tail Nymph (Sz 12)',    'Classic nymph pattern',                'Flies',       0.01, 6,  gen_random_uuid()),
('TST-005', 'Weight Forward Fly Line 5wt',    'Premium weight-forward fly line',      'Lines',       0.25, 7,  gen_random_uuid()),
('TST-006', 'Felt Sole Wading Boot',         'Premium felt-sole wading boot',        'Footwear',    2.50, 8,  gen_random_uuid()),
('TST-007', 'Tapered Leader 9ft 5X',         'Knotless tapered leader',              'Terminal',    0.02, 9,  gen_random_uuid()),
('TST-008', '9ft 5wt Fly Rod',               '5-weight 4-piece fly rod',             'Rods',        3.00, 10, gen_random_uuid()),
('TST-009', 'Large Slim Fly Box',            'Waterproof fly storage box',           'Accessories', 0.30, 11, gen_random_uuid()),
('TST-010', 'UV Wader Repair Kit',           'UV-cure wader patch kit',              'Repair',      0.15, 11, gen_random_uuid()),
('TST-011', '4pc Trout Rod 9ft',             '4-weight 4-piece rod',                 'Rods',        2.80, 3,  gen_random_uuid()),
('TST-012', 'Premium Fly Line WF5F',         'Weight-forward floating line',         'Lines',       0.25, 4,  gen_random_uuid()),
('TST-013', 'Stockingfoot Chest Waders',     'Breathable stockingfoot waders',       'Waders',      3.50, 5,  gen_random_uuid()),
('TST-014', 'Large Arbor Fly Reel',          'Large arbor fly reel',                 'Reels',       0.45, 6,  gen_random_uuid()),
('TST-015', 'Waterproof Sling Pack',         'Waterproof sling pack',                'Packs',       1.20, 7,  gen_random_uuid()),
('TST-016', 'Hare''s Ear Nymph (Sz 14)',     'Classic bead-head nymph',              'Flies',       0.01, 8,  gen_random_uuid()),
('TST-017', 'Copper John (Sz 16)',           'Weighted nymph pattern',               'Flies',       0.01, 9,  gen_random_uuid()),
('TST-018', 'Parachute Adams (Sz 18)',       'High-visibility dry fly',              'Flies',       0.01, 10, gen_random_uuid()),
('TST-019', 'Stimulator Orange (Sz 10)',     'Attractor dry fly pattern',            'Flies',       0.01, 11, gen_random_uuid()),
('TST-020', 'San Juan Worm Red (Sz 12)',     'Simple worm pattern',                  'Flies',       0.01, 12, gen_random_uuid());

INSERT INTO inventory (item_id, bin_id, warehouse_id, quantity_on_hand) VALUES
(1,  3,  1, 50),
(2,  4,  1, 50),
(3,  5,  1, 50),
(4,  6,  1, 50),
(5,  7,  1, 25),
(6,  8,  1, 10),
(7,  9,  1, 100),
(8,  10, 1, 15),
(9,  11, 1, 20),
(10, 11, 1, 30),
(11, 3,  1, 12),
(12, 4,  1, 20),
(13, 5,  1, 8),
(14, 6,  1, 10),
(15, 7,  1, 15),
(16, 8,  1, 40),
(17, 9,  1, 60),
(18, 10, 1, 45),
(19, 11, 1, 35),
(20, 12, 1, 200);

INSERT INTO users (username, password_hash, full_name, role, warehouse_id, allowed_functions, external_id)
VALUES ('admin', 'SEED_SCRIPT_WILL_REPLACE_THIS', 'Admin User', 'ADMIN', 1, '{}', gen_random_uuid());

INSERT INTO app_settings (key, value) VALUES ('session_timeout_hours', '8');
INSERT INTO app_settings (key, value) VALUES ('require_packing_before_shipping', 'true');
INSERT INTO app_settings (key, value) VALUES ('default_receiving_bin', '1');
INSERT INTO app_settings (key, value) VALUES ('allow_over_receiving', 'true');

INSERT INTO purchase_orders (po_number, po_barcode, vendor_name, status, expected_date, warehouse_id, created_by, external_id)
VALUES ('PO-2026-001', 'PO-2026-001', 'Test Vendor A', 'OPEN', CURRENT_DATE + INTERVAL '3 days', 1, 'admin', gen_random_uuid());
INSERT INTO purchase_order_lines (po_id, item_id, quantity_ordered, line_number) VALUES
(1, 1,  100, 1),
(1, 2,  100, 2),
(1, 3,  100, 3),
(1, 4,  100, 4),
(1, 5,  50,  5),
(1, 6,  20,  6),
(1, 7,  200, 7),
(1, 8,  30,  8),
(1, 9,  40,  9),
(1, 10, 60,  10);

INSERT INTO purchase_orders (po_number, po_barcode, vendor_name, status, expected_date, warehouse_id, created_by, external_id)
VALUES ('PO-2026-002', 'PO-2026-002', 'Test Vendor B', 'OPEN', CURRENT_DATE + INTERVAL '5 days', 1, 'admin', gen_random_uuid());
INSERT INTO purchase_order_lines (po_id, item_id, quantity_ordered, line_number) VALUES
(2, 11, 25, 1),
(2, 12, 25, 2),
(2, 13, 15, 3);

INSERT INTO purchase_orders (po_number, po_barcode, vendor_name, status, expected_date, warehouse_id, created_by, external_id)
VALUES ('PO-2026-003', 'PO-2026-003', 'Test Vendor A', 'OPEN', CURRENT_DATE + INTERVAL '7 days', 1, 'admin', gen_random_uuid());
INSERT INTO purchase_order_lines (po_id, item_id, quantity_ordered, line_number) VALUES
(3, 1,  50,  1),
(3, 2,  50,  2),
(3, 5,  25,  3),
(3, 14, 20,  4),
(3, 15, 30,  5),
(3, 16, 80,  6),
(3, 17, 100, 7),
(3, 18, 75,  8);

INSERT INTO purchase_orders (po_number, po_barcode, vendor_name, status, expected_date, warehouse_id, created_by, external_id)
VALUES ('PO-2026-004', 'PO-2026-004', 'Test Vendor C', 'OPEN', CURRENT_DATE + INTERVAL '10 days', 1, 'admin', gen_random_uuid());
INSERT INTO purchase_order_lines (po_id, item_id, quantity_ordered, line_number) VALUES
(4, 16, 50, 1),
(4, 17, 50, 2),
(4, 18, 50, 3),
(4, 19, 50, 4),
(4, 20, 50, 5);

INSERT INTO purchase_orders (po_number, po_barcode, vendor_name, status, expected_date, warehouse_id, created_by, external_id)
VALUES ('PO-2026-005', 'PO-2026-005', 'Test Vendor B', 'OPEN', CURRENT_DATE + INTERVAL '2 days', 1, 'admin', gen_random_uuid());
INSERT INTO purchase_order_lines (po_id, item_id, quantity_ordered, line_number) VALUES
(5, 20, 100, 1);

INSERT INTO sales_orders (so_number, so_barcode, customer_name, status, warehouse_id, ship_method, order_date, created_by, external_id) VALUES
('SO-2026-001', 'SO-2026-001', 'Test Customer 1', 'OPEN', 1, 'GROUND',  NOW(), 'admin', gen_random_uuid()),
('SO-2026-002', 'SO-2026-002', 'Test Customer 2', 'OPEN', 1, 'GROUND',  NOW(), 'admin', gen_random_uuid()),
('SO-2026-003', 'SO-2026-003', 'Test Customer 3', 'OPEN', 1, 'EXPRESS', NOW(), 'admin', gen_random_uuid()),
('SO-2026-004', 'SO-2026-004', 'Test Customer 4', 'OPEN', 1, 'GROUND',  NOW(), 'admin', gen_random_uuid()),
('SO-2026-005', 'SO-2026-005', 'Test Customer 5', 'OPEN', 1, 'EXPRESS', NOW(), 'admin', gen_random_uuid());

INSERT INTO sales_order_lines (so_id, item_id, quantity_ordered, line_number) VALUES
(1, 1, 2, 1),
(2, 5, 1, 1),
(3, 8, 1, 1),
(4, 9, 1, 1),
(5, 20, 5, 1);

INSERT INTO sales_orders (so_number, so_barcode, customer_name, status, warehouse_id, ship_method, order_date, created_by, external_id) VALUES
('SO-2026-006', 'SO-2026-006', 'Test Customer 1', 'OPEN', 1, 'GROUND',  NOW(), 'admin', gen_random_uuid()),
('SO-2026-007', 'SO-2026-007', 'Test Customer 2', 'OPEN', 1, 'EXPRESS', NOW(), 'admin', gen_random_uuid()),
('SO-2026-008', 'SO-2026-008', 'Test Customer 3', 'OPEN', 1, 'GROUND',  NOW(), 'admin', gen_random_uuid()),
('SO-2026-009', 'SO-2026-009', 'Test Customer 4', 'OPEN', 1, 'EXPRESS', NOW(), 'admin', gen_random_uuid()),
('SO-2026-010', 'SO-2026-010', 'Test Customer 5', 'OPEN', 1, 'GROUND',  NOW(), 'admin', gen_random_uuid());

INSERT INTO sales_order_lines (so_id, item_id, quantity_ordered, line_number) VALUES

(6, 1, 3, 1),   (6, 2, 2, 2),   (6, 3, 1, 3),

(7, 4, 2, 1),   (7, 5, 1, 2),   (7, 6, 1, 3),   (7, 7, 5, 4),

(8, 8, 1, 1),   (8, 9, 2, 2),   (8, 10, 3, 3),  (8, 11, 1, 4),  (8, 12, 2, 5),

(9, 13, 1, 1),  (9, 14, 1, 2),  (9, 15, 1, 3),

(10, 16, 5, 1), (10, 17, 5, 2), (10, 18, 5, 3), (10, 19, 5, 4);

INSERT INTO sales_orders (so_number, so_barcode, customer_name, status, warehouse_id, ship_method, order_date, created_by, external_id) VALUES
('SO-2026-011', 'SO-2026-011', 'Test Customer 1', 'OPEN', 1, 'GROUND',  NOW(), 'admin', gen_random_uuid()),
('SO-2026-012', 'SO-2026-012', 'Test Customer 2', 'OPEN', 1, 'GROUND',  NOW(), 'admin', gen_random_uuid()),
('SO-2026-013', 'SO-2026-013', 'Test Customer 3', 'OPEN', 1, 'EXPRESS', NOW(), 'admin', gen_random_uuid()),
('SO-2026-014', 'SO-2026-014', 'Test Customer 4', 'OPEN', 1, 'GROUND',  NOW(), 'admin', gen_random_uuid()),
('SO-2026-015', 'SO-2026-015', 'Test Customer 5', 'OPEN', 1, 'EXPRESS', NOW(), 'admin', gen_random_uuid());

INSERT INTO sales_order_lines (so_id, item_id, quantity_ordered, line_number) VALUES

(11, 1, 2, 1),  (11, 7, 3, 2),
(12, 1, 2, 1),  (12, 7, 3, 2),
(13, 1, 2, 1),  (13, 7, 3, 2),
(14, 1, 2, 1),  (14, 7, 3, 2),
(15, 1, 2, 1),  (15, 7, 3, 2);

INSERT INTO sales_orders (so_number, so_barcode, customer_name, status, warehouse_id, ship_method, order_date, created_by, external_id) VALUES
('SO-2026-016', 'SO-2026-016', 'Test Customer 1', 'OPEN', 1, 'GROUND',  NOW(), 'admin', gen_random_uuid()),
('SO-2026-017', 'SO-2026-017', 'Test Customer 2', 'OPEN', 1, 'EXPRESS', NOW(), 'admin', gen_random_uuid()),
('SO-2026-018', 'SO-2026-018', 'Test Customer 3', 'OPEN', 1, 'GROUND',  NOW(), 'admin', gen_random_uuid());

INSERT INTO sales_order_lines (so_id, item_id, quantity_ordered, line_number) VALUES

(16, 1, 1, 1),  (16, 4, 1, 2),  (16, 17, 1, 3), (16, 19, 1, 4),

(17, 2, 1, 1),  (17, 5, 1, 2),  (17, 18, 1, 3), (17, 20, 2, 4),

(18, 3, 1, 1),  (18, 6, 1, 2),  (18, 7, 1, 3),  (18, 9, 1, 4);

INSERT INTO sales_orders (so_number, so_barcode, customer_name, status, warehouse_id, ship_method, order_date, created_by, external_id) VALUES
('SO-2026-019', 'SO-2026-019', 'Test Customer 4', 'OPEN', 1, 'GROUND', NOW(), 'admin', gen_random_uuid()),
('SO-2026-020', 'SO-2026-020', 'Test Customer 5', 'OPEN', 1, 'GROUND', NOW(), 'admin', gen_random_uuid());

INSERT INTO sales_order_lines (so_id, item_id, quantity_ordered, line_number) VALUES

(19, 6, 99, 1),

(20, 20, 999, 1);
