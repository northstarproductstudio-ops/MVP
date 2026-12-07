-- A small but realistic workspace for the local stack, written in the pre-0008 shape.
--
-- local_stack.sh loads this after migrations 0001-0007 and before 0008-0012, so the
-- dimensional backfill has something to derive from and the screens come up populated.
-- It is invented data: three channels, three cities, six SKUs, no client information.
--
-- Two deliberate awkward cases, so the review queues are not empty:
--   * SKU-CHAI-250 appears in the feeds but not in the SKU master  -> product status 'pending'
--   * one crosswalk row is unmatched                              -> an item in the review queue

BEGIN;

INSERT INTO core.company (id, company_id, name, own_brand_names) VALUES
  ('11111111-1111-1111-1111-111111111111', '11111111-1111-1111-1111-111111111111',
   'The Select Aisle', ARRAY['Select Aisle']);

INSERT INTO core.chat_session (id, company_id, title) VALUES
  ('22222222-2222-2222-2222-222222222222', '11111111-1111-1111-1111-111111111111', 'November plan');

-- One field is left on needs_decision on purpose: it is what the Data mapping tab's
-- "missing variable mapping" list is there to surface, and what Show field jumps to.
INSERT INTO raw.dataset (id, company_id, session_id, file_name, content_sha256, storage_key,
                         file_type, status, rows_read, proposal) VALUES
  ('33333333-3333-3333-3333-333333333333', '11111111-1111-1111-1111-111111111111',
   '22222222-2222-2222-2222-222222222222', 'sales-orders-sep.csv',
   'a1b2c3d4e5f60718293a4b5c6d7e8f901a2b3c4d5e6f708192a3b4c5d6e7f801',
   'uploads/local/sales-orders-sep.csv', 'erp_sales_orders', 'parsed', 36,
   '{
     "file_type": "erp_sales_orders", "type_confidence": 0.97, "type_source": "adapter",
     "sheets": [{"sheet": "Sheet1", "header_row": 1, "use": true}],
     "fields": [
       {"sheet": "Sheet1", "source_field": "SalesOrder ID", "variable": "so_id", "state": "confirmed",
        "confidence": 1.0, "inferred_type": "text", "sample_values": ["SO-1", "SO-2"]},
       {"sheet": "Sheet1", "source_field": "Order Date", "variable": "order_date", "state": "confirmed",
        "confidence": 1.0, "inferred_type": "date", "sample_values": ["2026-09-01", "2026-09-02"]},
       {"sheet": "Sheet1", "source_field": "Customer Name", "variable": "customer_name",
        "state": "confirmed", "confidence": 1.0, "inferred_type": "text",
        "sample_values": ["Blinkit Commerce Pvt Ltd"]},
       {"sheet": "Sheet1", "source_field": "SKU", "variable": "sku_code", "state": "confirmed",
        "confidence": 1.0, "inferred_type": "text", "sample_values": ["SKU-MASALA-100"]},
       {"sheet": "Sheet1", "source_field": "QuantityOrdered", "variable": "qty_ordered",
        "state": "confirmed", "confidence": 1.0, "inferred_type": "integer", "sample_values": ["120", "64"]},
       {"sheet": "Sheet1", "source_field": "Ship City", "variable": "ship_city", "state": "confirmed",
        "confidence": 0.92, "inferred_type": "text", "sample_values": ["Bengaluru", "Chennai"]},
       {"sheet": "Sheet1", "source_field": "Warehouse Note", "variable": null,
        "state": "needs_decision", "confidence": 0.0, "inferred_type": "text",
        "sample_values": ["pick bay 4", "fragile", "split shipment"],
        "note": "No variable matches this column"}
     ]
   }'::jsonb);

INSERT INTO core.sku_master (company_id, dataset_id, sku_code, item_name, plan_category, mrp,
                             ean, pack_size, case_size, moq) VALUES
  ('11111111-1111-1111-1111-111111111111', NULL, 'SKU-MASALA-100', 'Garam Masala 100g', 'Spices',  95.00, '8901234500011', '100g', 24, 48),
  ('11111111-1111-1111-1111-111111111111', NULL, 'SKU-TURMER-200', 'Turmeric 200g',     'Spices',  70.00, '8901234500028', '200g', 24, 48),
  ('11111111-1111-1111-1111-111111111111', NULL, 'SKU-GHEE-500',   'Cow Ghee 500ml',    'Dairy',  610.00, '8901234500035', '500ml', 12, 24),
  ('11111111-1111-1111-1111-111111111111', NULL, 'SKU-HONEY-350',  'Forest Honey 350g', 'Pantry', 340.00, '8901234500042', '350g', 12, 24),
  ('11111111-1111-1111-1111-111111111111', NULL, 'SKU-ATTA-5KG',   'Chakki Atta 5kg',   'Staples',305.00, '8901234500059', '5kg',   4, 16);

INSERT INTO core.city_map (company_id, raw_city, city, source) VALUES
  ('11111111-1111-1111-1111-111111111111', 'bengaluru',       'Bangalore', 'seed'),
  ('11111111-1111-1111-1111-111111111111', 'bangalore',       'Bangalore', 'seed'),
  ('11111111-1111-1111-1111-111111111111', 'blr',             'Bangalore', 'user'),
  ('11111111-1111-1111-1111-111111111111', 'hyderabad',       'Hyderabad', 'seed'),
  ('11111111-1111-1111-1111-111111111111', 'secunderabad',    'Hyderabad', 'seed'),
  ('11111111-1111-1111-1111-111111111111', 'chennai',         'Chennai',   'seed');

INSERT INTO core.customer_rule (company_id, ord, match, pattern, platform) VALUES
  ('11111111-1111-1111-1111-111111111111', 1, 'contains', 'select aisle', 'internal'),
  ('11111111-1111-1111-1111-111111111111', 2, 'prefix',   'blink',        'blinkit'),
  ('11111111-1111-1111-1111-111111111111', 3, 'prefix',   'swiggy',       'instamart'),
  ('11111111-1111-1111-1111-111111111111', 4, 'prefix',   'zepto',        'zepto');

INSERT INTO core.customer_map (company_id, customer_name, platform, rule) VALUES
  ('11111111-1111-1111-1111-111111111111', 'Blinkit Commerce Pvt Ltd', 'blinkit',   'prefix:blink'),
  ('11111111-1111-1111-1111-111111111111', 'Swiggy Instamart',         'instamart', 'prefix:swiggy'),
  ('11111111-1111-1111-1111-111111111111', 'Zepto Marketplace',        'zepto',     'prefix:zepto'),
  ('11111111-1111-1111-1111-111111111111', 'Select Aisle Internal',    'internal',  'contains:select aisle');

-- platform item ids per channel. The last row is the unmatched one.
INSERT INTO core.sku_crosswalk (company_id, platform, platform_item_id, platform_name, sku_code,
                                match_method, score) VALUES
  ('11111111-1111-1111-1111-111111111111', 'blinkit',   'BL-1001', 'Garam Masala 100 g',  'SKU-MASALA-100', 'ean',    1.0),
  ('11111111-1111-1111-1111-111111111111', 'blinkit',   'BL-1002', 'Turmeric Powder 200g','SKU-TURMER-200', 'auto',   0.94),
  ('11111111-1111-1111-1111-111111111111', 'blinkit',   'BL-1003', 'Cow Ghee 500 ml',     'SKU-GHEE-500',   'auto',   0.97),
  ('11111111-1111-1111-1111-111111111111', 'instamart', 'IM-2001', 'Garam Masala 100g',   'SKU-MASALA-100', 'ean',    1.0),
  ('11111111-1111-1111-1111-111111111111', 'instamart', 'IM-2002', 'Forest Honey 350g',   'SKU-HONEY-350',  'manual', 1.0),
  ('11111111-1111-1111-1111-111111111111', 'zepto',     'ZP-3001', 'Chakki Atta 5 kg',    'SKU-ATTA-5KG',   'auto',   0.91),
  ('11111111-1111-1111-1111-111111111111', 'zepto',     'ZP-3099', 'Masala Chai 250g',     NULL,            'unmatched', NULL);

-- Sell-in: 36 lines over three months, three channels, three cities.
INSERT INTO core.sellin_line (company_id, dataset_id, row_no, so_id, so_number, order_date, status,
                              customer_name, platform, ship_city_raw, city, sku_code, item_name,
                              qty_ordered, qty_invoiced, item_price, mrp, line_key, is_internal)
SELECT '11111111-1111-1111-1111-111111111111', '33333333-3333-3333-3333-333333333333',
       n,
       'SO-' || n, 'SO/2026/' || lpad(n::text, 4, '0'),
       DATE '2026-07-05' + (n % 3) * 30 + (n % 7),
       'Invoiced',
       c.customer_name, c.platform, c.raw_city, c.city,
       s.sku_code, s.item_name,
       20 + (n * 7) % 180, 20 + (n * 7) % 180,
       round((s.mrp * 0.62)::numeric, 2), s.mrp,
       'LK-' || n, c.platform = 'internal'
FROM generate_series(1, 36) AS n
CROSS JOIN LATERAL (
  SELECT * FROM (VALUES
    ('Blinkit Commerce Pvt Ltd', 'blinkit',   'bengaluru',    'Bangalore'),
    ('Swiggy Instamart',         'instamart', 'hyderabad',    'Hyderabad'),
    ('Zepto Marketplace',        'zepto',     'chennai',      'Chennai'),
    ('Blinkit Commerce Pvt Ltd', 'blinkit',   'blr',          'Bangalore'),
    ('Swiggy Instamart',         'instamart', 'secunderabad', 'Hyderabad'),
    ('Select Aisle Internal',    'internal',  'bengaluru',    'Bangalore')
  ) AS t(customer_name, platform, raw_city, city) OFFSET (n % 6) LIMIT 1
) c
CROSS JOIN LATERAL (
  SELECT * FROM (VALUES
    ('SKU-MASALA-100', 'Garam Masala 100g',  95.00),
    ('SKU-TURMER-200', 'Turmeric 200g',      70.00),
    ('SKU-GHEE-500',   'Cow Ghee 500ml',    610.00),
    ('SKU-HONEY-350',  'Forest Honey 350g', 340.00),
    ('SKU-ATTA-5KG',   'Chakki Atta 5kg',   305.00),
    ('SKU-CHAI-250',   'Masala Chai 250g',  180.00)   -- not in the SKU master, on purpose
  ) AS t(sku_code, item_name, mrp) OFFSET (n % 6) LIMIT 1
) s;

INSERT INTO core.po_line (company_id, dataset_id, row_no, platform, po_number, po_date, status,
                          facility, city_raw, city, platform_item_id, platform_name, sku_code,
                          qty_ordered, qty_received, qty_open, unit_cost, mrp)
SELECT '11111111-1111-1111-1111-111111111111', '33333333-3333-3333-3333-333333333333',
       n, x.platform, 'PO-' || x.platform || '-' || n,
       DATE '2026-09-10' + (n % 12), 'completed',
       x.facility, x.raw_city, x.city, x.item_id, x.item_name, x.sku_code,
       60 + (n * 11) % 240, 60 + (n * 11) % 240, 0,
       round((x.mrp * 0.58)::numeric, 2), x.mrp
FROM generate_series(1, 12) AS n
CROSS JOIN LATERAL (
  SELECT * FROM (VALUES
    ('blinkit',   'BLR-DC-01', 'bengaluru', 'Bangalore', 'BL-1001', 'Garam Masala 100 g',   'SKU-MASALA-100',  95.00),
    ('blinkit',   'BLR-DC-01', 'bengaluru', 'Bangalore', 'BL-1003', 'Cow Ghee 500 ml',      'SKU-GHEE-500',   610.00),
    ('instamart', 'HYD-FC-02', 'hyderabad', 'Hyderabad', 'IM-2001', 'Garam Masala 100g',    'SKU-MASALA-100',  95.00),
    ('zepto',     'MAA-DC-03', 'chennai',   'Chennai',   'ZP-3001', 'Chakki Atta 5 kg',     'SKU-ATTA-5KG',   305.00)
  ) AS t(platform, facility, raw_city, city, item_id, item_name, sku_code, mrp) OFFSET (n % 4) LIMIT 1
) x;

INSERT INTO core.stock_snapshot (company_id, dataset_id, row_no, platform, snapshot_date, facility,
                                 city_raw, city, platform_item_id, platform_name, sku_code,
                                 soh_units, run_rate, doh)
SELECT '11111111-1111-1111-1111-111111111111', '33333333-3333-3333-3333-333333333333',
       n, x.platform, DATE '2026-09-28', x.facility, x.raw_city, x.city,
       x.item_id, x.item_name, x.sku_code,
       120 + (n * 37) % 600, round((8 + (n % 5) * 3.5)::numeric, 2), round((6 + (n % 9))::numeric, 2)
FROM generate_series(1, 8) AS n
CROSS JOIN LATERAL (
  SELECT * FROM (VALUES
    ('blinkit',   'BLR-DC-01', 'bengaluru', 'Bangalore', 'BL-1001', 'Garam Masala 100 g', 'SKU-MASALA-100'),
    ('blinkit',   'BLR-DC-01', 'bengaluru', 'Bangalore', 'BL-1002', 'Turmeric Powder 200g','SKU-TURMER-200'),
    ('instamart', 'HYD-FC-02', 'hyderabad', 'Hyderabad', 'IM-2002', 'Forest Honey 350g',  'SKU-HONEY-350'),
    ('zepto',     'MAA-DC-03', 'chennai',   'Chennai',   'ZP-3001', 'Chakki Atta 5 kg',   'SKU-ATTA-5KG')
  ) AS t(platform, facility, raw_city, city, item_id, item_name, sku_code) OFFSET (n % 4) LIMIT 1
) x;

INSERT INTO core.market_daily (company_id, dataset_id, row_no, platform, market_date, variant_id,
                               platform_item_id, sku_code, brand, is_own_brand, category,
                               product_name, pack_size, sales_mrp, sales_sp, mrp, sp,
                               discount_pct, osa_pct, cat_share_mrp, cat_share_sp, city)
SELECT '11111111-1111-1111-1111-111111111111', '33333333-3333-3333-3333-333333333333',
       n, x.platform, DATE '2026-09-20' + (n % 8), 'V-' || x.item_id || '-' || n,
       x.item_id, x.sku_code, x.brand, x.brand = 'Select Aisle', x.category,
       x.item_name, x.pack, round((x.mrp * (40 + n))::numeric, 2), round((x.mrp * 0.88 * (40 + n))::numeric, 2),
       x.mrp, round((x.mrp * 0.88)::numeric, 2), 0.12, round((0.82 + (n % 5) * 0.03)::numeric, 4),
       round((0.08 + (n % 4) * 0.01)::numeric, 6), round((0.07 + (n % 4) * 0.01)::numeric, 6), x.city
FROM generate_series(1, 16) AS n
CROSS JOIN LATERAL (
  SELECT * FROM (VALUES
    ('blinkit',   'BL-1001', 'SKU-MASALA-100', 'Select Aisle', 'Spices',  'Garam Masala 100 g',  '100g',  95.00, 'Bangalore'),
    ('blinkit',   'BL-1003', 'SKU-GHEE-500',   'Select Aisle', 'Dairy',   'Cow Ghee 500 ml',     '500ml',610.00, 'Bangalore'),
    ('instamart', 'IM-2002', 'SKU-HONEY-350',  'Select Aisle', 'Pantry',  'Forest Honey 350g',   '350g', 340.00, 'Hyderabad'),
    ('zepto',     'ZP-3001', 'SKU-ATTA-5KG',   'Select Aisle', 'Staples', 'Chakki Atta 5 kg',    '5kg',  305.00, 'Chennai')
  ) AS t(platform, item_id, sku_code, brand, category, item_name, pack, mrp, city) OFFSET (n % 4) LIMIT 1
) x;

COMMIT;
