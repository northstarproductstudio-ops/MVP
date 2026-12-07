-- 0010 (phase 2): the import tier and resolved facts.
--
-- Three changes, in order:
--   1. raw.dataset splits into raw.inbox_file (the file, identified by its content hash)
--      and raw.import_event (one attempt at importing it). raw.dataset is dropped, not
--      viewed: leaving the old name behind is the parallel schema the brief forbids, and
--      a two-table join is not auto-updatable anyway, so every writer is rewritten.
--   2. Facts gain the surrogate keys, the unit of measure and the currency the invariants
--      require, and their two clocks are named: the business date each already carries,
--      and ingested_at (was created_at) for arrival. dataset_id becomes import_id.
--   3. raw.quarantine_row: a fact whose link does not exist is parked and classified, not
--      dropped.
--
-- The text columns (platform, city, sku_code, facility) stay beside the new ids. They are
-- what steps 1-11 and the snapshot read, so keeping them makes this migration behaviour-
-- neutral; they become derived-for-display in a later pass once the pipeline reads ids.

-- ------------------------------------------------------------------- 1. the import tier

CREATE TABLE raw.inbox_file (
  inbox_file_id     uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  company_id        uuid NOT NULL,
  content_sha256    text NOT NULL,
  byte_size         bigint,
  original_filename text NOT NULL,
  storage_key       text NOT NULL,
  uploaded_at       timestamptz NOT NULL DEFAULT now(),
  detected_template text,
  detection_score   numeric(9,6),
  detection_source  text CHECK (detection_source IN ('adapter', 'agent', 'user', 'saved')),
  UNIQUE (company_id, content_sha256)
);

-- mode: 'replace' re-imports a file already imported (the old rows for that import are
-- replaced); 'append' is the first import. Dedupe is on the file's hash, so a second
-- upload of identical bytes finds the inbox_file and returns its existing import_event.
CREATE TABLE raw.import_event (
  import_id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  company_id         uuid NOT NULL,
  inbox_file_id      uuid NOT NULL REFERENCES raw.inbox_file(inbox_file_id) ON DELETE CASCADE,
  session_id         uuid NOT NULL REFERENCES core.chat_session(id) ON DELETE CASCADE,
  module             text,
  template           text,
  mode               text NOT NULL DEFAULT 'append' CHECK (mode IN ('append', 'replace')),
  rows_read          integer,
  rows_written       integer,
  rows_rejected      integer,
  started_at         timestamptz NOT NULL DEFAULT now(),
  finished_at        timestamptz,
  status             text NOT NULL DEFAULT 'uploaded'
                     CHECK (status IN ('uploaded', 'parsing', 'parsed', 'mapped', 'ready', 'failed', 'duplicate')),
  warnings           jsonb NOT NULL DEFAULT '[]',
  proposal           jsonb,
  progress           jsonb NOT NULL DEFAULT '{}',
  error              text,
  mapping_version_id uuid
);
CREATE INDEX ON raw.import_event (session_id, status);
CREATE INDEX ON raw.import_event (company_id, started_at DESC);
CREATE INDEX ON raw.import_event (inbox_file_id);

-- Carry every dataset across: the file half keyed on its hash, the import half keeping
-- the dataset's own id so every dataset_id already written on a fact row stays valid.
INSERT INTO raw.inbox_file (company_id, content_sha256, byte_size, original_filename, storage_key,
                            uploaded_at, detected_template, detection_score, detection_source)
SELECT DISTINCT ON (company_id, content_sha256)
       company_id, content_sha256, file_size, file_name, storage_key, created_at,
       file_type, type_score, type_source
FROM raw.dataset
ORDER BY company_id, content_sha256, created_at DESC;

INSERT INTO raw.import_event (import_id, company_id, inbox_file_id, session_id, module, template, mode,
                              rows_read, rows_written, started_at, finished_at, status, warnings,
                              proposal, progress, error, mapping_version_id)
SELECT d.id, d.company_id, f.inbox_file_id, d.session_id,
       (SELECT t.group_key FROM (VALUES
          ('erp_sales_orders', 'sellin'), ('platform_po_instamart', 'po'), ('platform_po_zepto', 'po'),
          ('platform_po_bigbasket', 'po'), ('platform_stock_blinkit', 'stock'),
          ('market_category_insight', 'market'), ('sku_master', 'sku_master'), ('custom', 'custom')
        ) AS t(key, group_key) WHERE t.key = d.file_type),
       d.file_type, 'append', d.rows_read, d.rows_read, d.created_at,
       CASE WHEN d.status IN ('ready', 'failed', 'duplicate') THEN d.created_at END,
       d.status, d.warnings, d.proposal, d.progress, d.error, d.mapping_version_id
FROM raw.dataset d
JOIN raw.inbox_file f ON f.company_id = d.company_id AND f.content_sha256 = d.content_sha256;

-- ------------------------------------------------------- 2. repoint provenance, rename it
-- Every fact already carries the dataset it arrived in; that dataset is now an import, so
-- the column takes the invariant's name and points at import_event.

ALTER TABLE raw.raw_record      DROP CONSTRAINT raw_record_dataset_id_fkey;
ALTER TABLE core.sellin_line    DROP CONSTRAINT sellin_line_dataset_id_fkey;
ALTER TABLE core.po_line        DROP CONSTRAINT po_line_dataset_id_fkey;
ALTER TABLE core.stock_snapshot DROP CONSTRAINT stock_snapshot_dataset_id_fkey;
ALTER TABLE core.market_daily   DROP CONSTRAINT market_daily_dataset_id_fkey;
ALTER TABLE core.extra_value    DROP CONSTRAINT extra_value_dataset_id_fkey;
ALTER TABLE core.sku_master     DROP CONSTRAINT sku_master_dataset_id_fkey;

DROP TABLE raw.dataset;

ALTER TABLE raw.raw_record      RENAME COLUMN dataset_id TO import_id;
ALTER TABLE core.sellin_line    RENAME COLUMN dataset_id TO import_id;
ALTER TABLE core.po_line        RENAME COLUMN dataset_id TO import_id;
ALTER TABLE core.stock_snapshot RENAME COLUMN dataset_id TO import_id;
ALTER TABLE core.market_daily   RENAME COLUMN dataset_id TO import_id;
ALTER TABLE core.extra_value    RENAME COLUMN dataset_id TO import_id;
ALTER TABLE core.sku_master     RENAME COLUMN dataset_id TO import_id;

ALTER TABLE raw.raw_record      ADD FOREIGN KEY (import_id) REFERENCES raw.import_event(import_id) ON DELETE CASCADE;
ALTER TABLE core.sellin_line    ADD FOREIGN KEY (import_id) REFERENCES raw.import_event(import_id) ON DELETE CASCADE;
ALTER TABLE core.po_line        ADD FOREIGN KEY (import_id) REFERENCES raw.import_event(import_id) ON DELETE CASCADE;
ALTER TABLE core.stock_snapshot ADD FOREIGN KEY (import_id) REFERENCES raw.import_event(import_id) ON DELETE CASCADE;
ALTER TABLE core.market_daily   ADD FOREIGN KEY (import_id) REFERENCES raw.import_event(import_id) ON DELETE CASCADE;
ALTER TABLE core.extra_value    ADD FOREIGN KEY (import_id) REFERENCES raw.import_event(import_id) ON DELETE CASCADE;
ALTER TABLE core.sku_master     ADD FOREIGN KEY (import_id) REFERENCES raw.import_event(import_id) ON DELETE SET NULL;

-- Two clocks: the business date each fact already carries, and arrival. created_at was
-- already the arrival time; naming it says so.
-- The queue and the snapshot name datasets too; an import is what they meant.
ALTER TABLE meta.job_queue          RENAME COLUMN dataset_id  TO import_id;
ALTER TABLE meta.workspace_snapshot RENAME COLUMN dataset_ids TO import_ids;

ALTER TABLE raw.raw_record      RENAME COLUMN created_at TO ingested_at;
ALTER TABLE core.sellin_line    RENAME COLUMN created_at TO ingested_at;
ALTER TABLE core.po_line        RENAME COLUMN created_at TO ingested_at;
ALTER TABLE core.stock_snapshot RENAME COLUMN created_at TO ingested_at;
ALTER TABLE core.market_daily   RENAME COLUMN created_at TO ingested_at;
ALTER TABLE core.extra_value    RENAME COLUMN created_at TO ingested_at;

-- ------------------------------------------------- 3. surrogate keys, units and currency
-- Invariant 3: nothing is keyed on a vendor string. Invariant 8: every quantity has a
-- unit of measure, every money column a currency. One qty_uom per table, because every
-- quantity on a fact row counts the same thing.

ALTER TABLE core.sellin_line
  ADD COLUMN product_id uuid REFERENCES core.product(product_id),
  ADD COLUMN channel_id uuid REFERENCES core.channel(channel_id),
  ADD COLUMN city_id    uuid REFERENCES core.city(city_id),
  ADD COLUMN qty_uom    text NOT NULL DEFAULT 'each',
  ADD COLUMN currency   text;
CREATE INDEX ON core.sellin_line (company_id, product_id, order_date);
CREATE INDEX ON core.sellin_line (company_id, channel_id, city_id);

ALTER TABLE core.po_line
  ADD COLUMN product_id  uuid REFERENCES core.product(product_id),
  ADD COLUMN channel_id  uuid REFERENCES core.channel(channel_id),
  ADD COLUMN facility_id uuid REFERENCES core.facility(facility_id),
  ADD COLUMN city_id     uuid REFERENCES core.city(city_id),
  ADD COLUMN qty_uom     text NOT NULL DEFAULT 'each',
  ADD COLUMN currency    text;
CREATE INDEX ON core.po_line (company_id, product_id, channel_id);

ALTER TABLE core.stock_snapshot
  ADD COLUMN product_id  uuid REFERENCES core.product(product_id),
  ADD COLUMN channel_id  uuid REFERENCES core.channel(channel_id),
  ADD COLUMN facility_id uuid REFERENCES core.facility(facility_id),
  ADD COLUMN city_id     uuid REFERENCES core.city(city_id),
  ADD COLUMN qty_uom     text NOT NULL DEFAULT 'each';
CREATE INDEX ON core.stock_snapshot (company_id, product_id, snapshot_date);

-- store_raw is the store name as the feed writes it. No template in the library carries
-- store grain today (feed_capability.carries_store_grain is false everywhere), so it stays
-- null until one does; worker/resolve.py auto-registers a dark_store the moment it is set.
-- presence and stock_status are what the brief asks a market feed to carry. osa_pct is
-- the on-shelf-availability percentage the Dcluttr feed already gives; presence is the
-- boolean a planner reads. Nothing computes one from the other here: presence is written
-- by the importer from whatever the feed states, null when the feed is silent.
ALTER TABLE core.market_daily
  ADD COLUMN product_id    uuid REFERENCES core.product(product_id),
  ADD COLUMN channel_id    uuid REFERENCES core.channel(channel_id),
  ADD COLUMN city_id       uuid REFERENCES core.city(city_id),
  ADD COLUMN dark_store_id uuid REFERENCES core.dark_store(dark_store_id),
  ADD COLUMN store_raw     text,
  ADD COLUMN presence      boolean,
  ADD COLUMN stock_status  text CHECK (stock_status IN ('in_stock', 'out_of_stock', 'limited', 'unknown')),
  ADD COLUMN currency      text;
CREATE INDEX ON core.market_daily (company_id, product_id, market_date);
CREATE INDEX ON core.market_daily (company_id, dark_store_id);

ALTER TABLE core.sku_master
  ADD COLUMN currency text;

-- Plan output is quantities too, and invariant 8 has no exceptions. 'each' matches what
-- the pipeline produces today; nothing converts, so a plan in cases means a rerun.
ALTER TABLE core.dp_output       ADD COLUMN qty_uom text NOT NULL DEFAULT 'each';
ALTER TABLE core.dp_line_version ADD COLUMN qty_uom text NOT NULL DEFAULT 'each';

-- ------------------------------------------------------------------- backfill the links
-- Derived from the text columns the importer already resolved, through the masters 0008
-- and 0009 built. A row whose text never resolved gets a null id and is picked up by the
-- quarantine sweep in worker/resolve.py, not silently dropped.

UPDATE core.sellin_line s SET product_id = p.product_id
FROM core.product p WHERE p.company_id = s.company_id AND p.sku_code = s.sku_code;
UPDATE core.sellin_line s SET channel_id = ch.channel_id
FROM core.channel ch WHERE ch.company_id = s.company_id AND ch.channel_code = s.platform;
UPDATE core.sellin_line s SET city_id = c.city_id
FROM core.city c WHERE c.company_id = s.company_id AND c.city_code = lower(btrim(s.city));
UPDATE core.sellin_line s SET currency = co.base_currency
FROM core.company co WHERE co.company_id = s.company_id
  AND (s.item_price IS NOT NULL OR s.mrp IS NOT NULL);

UPDATE core.po_line s SET product_id = p.product_id
FROM core.product p WHERE p.company_id = s.company_id AND p.sku_code = s.sku_code;
UPDATE core.po_line s SET channel_id = ch.channel_id
FROM core.channel ch WHERE ch.company_id = s.company_id AND ch.channel_code = s.platform;
UPDATE core.po_line s SET city_id = c.city_id
FROM core.city c WHERE c.company_id = s.company_id AND c.city_code = lower(btrim(s.city));
UPDATE core.po_line s SET facility_id = f.facility_id
FROM core.facility f WHERE f.company_id = s.company_id AND f.channel_id = s.channel_id AND f.code = s.facility;
UPDATE core.po_line s SET currency = co.base_currency
FROM core.company co WHERE co.company_id = s.company_id
  AND (s.unit_cost IS NOT NULL OR s.mrp IS NOT NULL);

UPDATE core.stock_snapshot s SET product_id = p.product_id
FROM core.product p WHERE p.company_id = s.company_id AND p.sku_code = s.sku_code;
UPDATE core.stock_snapshot s SET channel_id = ch.channel_id
FROM core.channel ch WHERE ch.company_id = s.company_id AND ch.channel_code = s.platform;
UPDATE core.stock_snapshot s SET city_id = c.city_id
FROM core.city c WHERE c.company_id = s.company_id AND c.city_code = lower(btrim(s.city));
UPDATE core.stock_snapshot s SET facility_id = f.facility_id
FROM core.facility f WHERE f.company_id = s.company_id AND f.channel_id = s.channel_id AND f.code = s.facility;

UPDATE core.market_daily s SET product_id = p.product_id
FROM core.product p WHERE p.company_id = s.company_id AND p.sku_code = s.sku_code;
UPDATE core.market_daily s SET channel_id = ch.channel_id
FROM core.channel ch WHERE ch.company_id = s.company_id AND ch.channel_code = s.platform;
UPDATE core.market_daily s SET city_id = c.city_id
FROM core.city c WHERE c.company_id = s.company_id AND c.city_code = lower(btrim(s.city));
UPDATE core.market_daily s SET currency = co.base_currency
FROM core.company co WHERE co.company_id = s.company_id
  AND (s.sales_mrp IS NOT NULL OR s.sales_sp IS NOT NULL OR s.mrp IS NOT NULL OR s.sp IS NOT NULL);

UPDATE core.sku_master s SET currency = co.base_currency
FROM core.company co WHERE co.company_id = s.company_id AND s.mrp IS NOT NULL;

-- ---------------------------------------------------------------------- 4. quarantine
-- Invariant 9: a fact whose link does not exist is quarantined, not dropped, and carries
-- the step that failed so a review queue can act on it. The raw payload is kept whole so
-- the row can be replayed once the link exists.

CREATE TABLE raw.quarantine_row (
  quarantine_row_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  company_id        uuid NOT NULL,
  import_id         uuid NOT NULL REFERENCES raw.import_event(import_id) ON DELETE CASCADE,
  module            text NOT NULL,
  row_num           integer,
  payload           jsonb NOT NULL,
  reason            text NOT NULL CHECK (reason IN ('unmatched_item', 'unresolved_store',
                                                    'unresolved_city', 'unmapped_route', 'no_listing')),
  detail            text,
  ingested_at       timestamptz NOT NULL DEFAULT now(),
  resolved_at       timestamptz,
  resolved_by       uuid
);
CREATE INDEX ON raw.quarantine_row (company_id, reason) WHERE resolved_at IS NULL;
CREATE INDEX ON raw.quarantine_row (import_id);

-- --------------------------------------------------------------- 5. raw per template
-- The brief asks for one raw relation per source template carrying the file's own
-- columns. raw.raw_record already stores every row as jsonb keyed by the file's own
-- header, which is the most faithful form of "exactly as the file carries them" — it
-- keeps columns no adapter knows about. These views give each template its own relation
-- over that store without a migration every time a vendor adds a column. The key list
-- follows config/seed/file_types.yaml; a column the file lacks reads as null.

CREATE VIEW raw.erp_sales_orders WITH (security_invoker = true) AS
SELECT r.company_id, r.import_id, r.row_no AS row_num, r.ingested_at, r.sheet,
       r.data ->> 'SalesOrder ID' AS "SalesOrder ID", r.data ->> 'Order Date' AS "Order Date",
       r.data ->> 'Status' AS "Status", r.data ->> 'Customer Name' AS "Customer Name",
       r.data ->> 'SKU' AS "SKU", r.data ->> 'QuantityOrdered' AS "QuantityOrdered",
       r.data ->> 'Branch ID' AS "Branch ID", r.data AS raw_row
FROM raw.raw_record r JOIN raw.import_event e ON e.import_id = r.import_id
WHERE e.template = 'erp_sales_orders';

CREATE VIEW raw.platform_po_instamart WITH (security_invoker = true) AS
SELECT r.company_id, r.import_id, r.row_no AS row_num, r.ingested_at, r.sheet,
       r.data ->> 'PoNumber' AS "PoNumber", r.data ->> 'FacilityId' AS "FacilityId",
       r.data ->> 'City' AS "City", r.data ->> 'OrderedQty' AS "OrderedQty",
       r.data ->> 'ReceivedQty' AS "ReceivedQty", r.data ->> 'BalancedQty' AS "BalancedQty",
       r.data ->> 'SkuCode' AS "SkuCode", r.data AS raw_row
FROM raw.raw_record r JOIN raw.import_event e ON e.import_id = r.import_id
WHERE e.template = 'platform_po_instamart';

CREATE VIEW raw.platform_po_zepto WITH (security_invoker = true) AS
SELECT r.company_id, r.import_id, r.row_no AS row_num, r.ingested_at, r.sheet,
       r.data ->> 'PO No.' AS "PO No.", r.data ->> 'Del Location' AS "Del Location",
       r.data ->> 'SKU' AS "SKU", r.data ->> 'EAN' AS "EAN", r.data ->> 'Qty' AS "Qty",
       r.data ->> 'ASN Quantity' AS "ASN Quantity", r.data ->> 'GRN Quantity' AS "GRN Quantity",
       r.data AS raw_row
FROM raw.raw_record r JOIN raw.import_event e ON e.import_id = r.import_id
WHERE e.template = 'platform_po_zepto';

CREATE VIEW raw.platform_po_bigbasket WITH (security_invoker = true) AS
SELECT r.company_id, r.import_id, r.row_no AS row_num, r.ingested_at, r.sheet,
       r.data ->> 'po_no' AS po_no, r.data ->> 'source_sku_id' AS source_sku_id,
       r.data ->> 'po_quantity' AS po_quantity, r.data ->> 'grn_quantity' AS grn_quantity,
       r.data ->> 'quantity_fillrate' AS quantity_fillrate, r.data ->> 'po_type' AS po_type,
       r.data AS raw_row
FROM raw.raw_record r JOIN raw.import_event e ON e.import_id = r.import_id
WHERE e.template = 'platform_po_bigbasket';

CREATE VIEW raw.platform_stock_blinkit WITH (security_invoker = true) AS
SELECT r.company_id, r.import_id, r.row_no AS row_num, r.ingested_at, r.sheet,
       r.data ->> 'backend_facility_id' AS backend_facility_id, r.data ->> 'item_id' AS item_id,
       r.data ->> 'backend_inv_qty' AS backend_inv_qty, r.data ->> 'frontend_inv_qty' AS frontend_inv_qty,
       r.data ->> 'RR' AS "RR", r.data ->> 'DOH' AS "DOH", r.data AS raw_row
FROM raw.raw_record r JOIN raw.import_event e ON e.import_id = r.import_id
WHERE e.template = 'platform_stock_blinkit';

CREATE VIEW raw.market_category_insight WITH (security_invoker = true) AS
SELECT r.company_id, r.import_id, r.row_no AS row_num, r.ingested_at, r.sheet,
       r.data ->> 'Date' AS "Date", r.data ->> 'Variant ID' AS "Variant ID",
       r.data ->> 'Item ID' AS "Item ID", r.data ->> 'Brand' AS "Brand",
       r.data ->> 'Category' AS "Category", r.data ->> 'Wt. OSA %' AS "Wt. OSA %",
       r.data ->> 'Est Category Share SP' AS "Est Category Share SP", r.data AS raw_row
FROM raw.raw_record r JOIN raw.import_event e ON e.import_id = r.import_id
WHERE e.template = 'market_category_insight';

CREATE VIEW raw.sku_master WITH (security_invoker = true) AS
SELECT r.company_id, r.import_id, r.row_no AS row_num, r.ingested_at, r.sheet,
       r.data ->> 'SKU' AS "SKU", r.data ->> 'case size' AS "case size",
       r.data ->> 'MOQ' AS "MOQ", r.data ->> 'category' AS "category", r.data AS raw_row
FROM raw.raw_record r JOIN raw.import_event e ON e.import_id = r.import_id
WHERE e.template = 'sku_master';

CREATE VIEW raw.custom WITH (security_invoker = true) AS
SELECT r.company_id, r.import_id, r.row_no AS row_num, r.ingested_at, r.sheet, r.data AS raw_row
FROM raw.raw_record r JOIN raw.import_event e ON e.import_id = r.import_id
WHERE e.template = 'custom';

-- ----------------------------------------------------------------------------- 6. RLS
-- Same shape as 0005 and 0008, minus DELETE.

DO $$
DECLARE
  n text;
  fqn text;
BEGIN
  FOREACH n IN ARRAY ARRAY['inbox_file', 'import_event', 'quarantine_row'] LOOP
    fqn := format('raw.%I', n);
    EXECUTE format('ALTER TABLE %s ENABLE ROW LEVEL SECURITY', fqn);
    EXECUTE format('GRANT SELECT, INSERT, UPDATE ON %s TO app_api', fqn);
    EXECUTE format('DROP POLICY IF EXISTS tenant_isolation ON %s', fqn);
    EXECUTE format($p$CREATE POLICY tenant_isolation ON %s TO app_api
      USING (company_id = meta.current_company())
      WITH CHECK (company_id = meta.current_company())$p$, fqn);
  END LOOP;
  FOREACH n IN ARRAY ARRAY['erp_sales_orders', 'platform_po_instamart', 'platform_po_zepto',
                           'platform_po_bigbasket', 'platform_stock_blinkit',
                           'market_category_insight', 'sku_master', 'custom'] LOOP
    EXECUTE format('GRANT SELECT ON raw.%I TO app_api', n);
  END LOOP;
END$$;

-- Snapshots pin a parquet schema, and the facts' provenance column just changed name, so
-- every chat rebuilds its snapshot on next use rather than reading a stale one.
UPDATE core.chat_session SET current_snapshot_id = NULL;
