-- Reverse 0010: fold inbox_file + import_event back into raw.dataset, drop the surrogate
-- keys, units, currencies and the quarantine table, and put the column names back.
--
-- Quarantined rows are lost on the way back: raw.dataset has nowhere to hold them. The
-- raw records they came from survive, so a re-apply re-quarantines them.

DROP VIEW raw.erp_sales_orders;
DROP VIEW raw.platform_po_instamart;
DROP VIEW raw.platform_po_zepto;
DROP VIEW raw.platform_po_bigbasket;
DROP VIEW raw.platform_stock_blinkit;
DROP VIEW raw.market_category_insight;
DROP VIEW raw.sku_master;
DROP VIEW raw.custom;
DROP TABLE raw.quarantine_row;

ALTER TABLE core.sellin_line    DROP COLUMN product_id, DROP COLUMN channel_id, DROP COLUMN city_id,
                                DROP COLUMN qty_uom, DROP COLUMN currency;
ALTER TABLE core.po_line        DROP COLUMN product_id, DROP COLUMN channel_id, DROP COLUMN facility_id,
                                DROP COLUMN city_id, DROP COLUMN qty_uom, DROP COLUMN currency;
ALTER TABLE core.stock_snapshot DROP COLUMN product_id, DROP COLUMN channel_id, DROP COLUMN facility_id,
                                DROP COLUMN city_id, DROP COLUMN qty_uom;
ALTER TABLE core.market_daily   DROP COLUMN product_id, DROP COLUMN channel_id, DROP COLUMN city_id,
                                DROP COLUMN dark_store_id, DROP COLUMN store_raw, DROP COLUMN presence,
                                DROP COLUMN stock_status,
                                DROP COLUMN currency;
ALTER TABLE core.sku_master     DROP COLUMN currency;
ALTER TABLE core.dp_output       DROP COLUMN qty_uom;
ALTER TABLE core.dp_line_version DROP COLUMN qty_uom;

ALTER TABLE meta.job_queue          RENAME COLUMN import_id  TO dataset_id;
ALTER TABLE meta.workspace_snapshot RENAME COLUMN import_ids TO dataset_ids;

ALTER TABLE raw.raw_record      RENAME COLUMN ingested_at TO created_at;
ALTER TABLE core.sellin_line    RENAME COLUMN ingested_at TO created_at;
ALTER TABLE core.po_line        RENAME COLUMN ingested_at TO created_at;
ALTER TABLE core.stock_snapshot RENAME COLUMN ingested_at TO created_at;
ALTER TABLE core.market_daily   RENAME COLUMN ingested_at TO created_at;
ALTER TABLE core.extra_value    RENAME COLUMN ingested_at TO created_at;

CREATE TABLE raw.dataset (
  id                  uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  company_id          uuid NOT NULL,
  created_at          timestamptz NOT NULL DEFAULT now(),
  session_id          uuid NOT NULL REFERENCES core.chat_session(id) ON DELETE CASCADE,
  file_name           text NOT NULL,
  file_size           bigint,
  content_sha256      text NOT NULL,
  storage_key         text NOT NULL,
  file_type           text,
  type_score          numeric(9,6),
  type_source         text CHECK (type_source IN ('adapter', 'agent', 'user', 'saved')),
  status              text NOT NULL DEFAULT 'uploaded'
                      CHECK (status IN ('uploaded', 'parsing', 'parsed', 'mapped', 'ready', 'failed', 'duplicate')),
  rows_read           integer,
  warnings            jsonb NOT NULL DEFAULT '[]',
  proposal            jsonb,
  progress            jsonb NOT NULL DEFAULT '{}',
  error               text,
  mapping_version_id  uuid
);
CREATE UNIQUE INDEX dataset_company_sha ON raw.dataset (company_id, content_sha256)
  WHERE status <> 'duplicate' AND status <> 'failed';
CREATE INDEX ON raw.dataset (session_id, status);

INSERT INTO raw.dataset (id, company_id, created_at, session_id, file_name, file_size, content_sha256,
                         storage_key, file_type, type_score, type_source, status, rows_read, warnings,
                         proposal, progress, error, mapping_version_id)
SELECT e.import_id, e.company_id, e.started_at, e.session_id, f.original_filename, f.byte_size,
       f.content_sha256, f.storage_key, e.template, f.detection_score, f.detection_source,
       e.status, e.rows_read, e.warnings, e.proposal, e.progress, e.error, e.mapping_version_id
FROM raw.import_event e JOIN raw.inbox_file f ON f.inbox_file_id = e.inbox_file_id;

ALTER TABLE raw.raw_record      DROP CONSTRAINT raw_record_import_id_fkey;
ALTER TABLE core.sellin_line    DROP CONSTRAINT sellin_line_import_id_fkey;
ALTER TABLE core.po_line        DROP CONSTRAINT po_line_import_id_fkey;
ALTER TABLE core.stock_snapshot DROP CONSTRAINT stock_snapshot_import_id_fkey;
ALTER TABLE core.market_daily   DROP CONSTRAINT market_daily_import_id_fkey;
ALTER TABLE core.extra_value    DROP CONSTRAINT extra_value_import_id_fkey;
ALTER TABLE core.sku_master     DROP CONSTRAINT sku_master_import_id_fkey;

ALTER TABLE raw.raw_record      RENAME COLUMN import_id TO dataset_id;
ALTER TABLE core.sellin_line    RENAME COLUMN import_id TO dataset_id;
ALTER TABLE core.po_line        RENAME COLUMN import_id TO dataset_id;
ALTER TABLE core.stock_snapshot RENAME COLUMN import_id TO dataset_id;
ALTER TABLE core.market_daily   RENAME COLUMN import_id TO dataset_id;
ALTER TABLE core.extra_value    RENAME COLUMN import_id TO dataset_id;
ALTER TABLE core.sku_master     RENAME COLUMN import_id TO dataset_id;

ALTER TABLE raw.raw_record      ADD FOREIGN KEY (dataset_id) REFERENCES raw.dataset(id) ON DELETE CASCADE;
ALTER TABLE core.sellin_line    ADD FOREIGN KEY (dataset_id) REFERENCES raw.dataset(id) ON DELETE CASCADE;
ALTER TABLE core.po_line        ADD FOREIGN KEY (dataset_id) REFERENCES raw.dataset(id) ON DELETE CASCADE;
ALTER TABLE core.stock_snapshot ADD FOREIGN KEY (dataset_id) REFERENCES raw.dataset(id) ON DELETE CASCADE;
ALTER TABLE core.market_daily   ADD FOREIGN KEY (dataset_id) REFERENCES raw.dataset(id) ON DELETE CASCADE;
ALTER TABLE core.extra_value    ADD FOREIGN KEY (dataset_id) REFERENCES raw.dataset(id) ON DELETE CASCADE;
ALTER TABLE core.sku_master     ADD FOREIGN KEY (dataset_id) REFERENCES raw.dataset(id) ON DELETE SET NULL;

DROP TABLE raw.import_event;
DROP TABLE raw.inbox_file;

ALTER TABLE raw.dataset ENABLE ROW LEVEL SECURITY;
GRANT SELECT, INSERT, UPDATE, DELETE ON raw.dataset TO app_api;  -- as 0005 had it
CREATE POLICY tenant_isolation ON raw.dataset TO app_api
  USING (company_id = meta.current_company()) WITH CHECK (company_id = meta.current_company());

UPDATE core.chat_session SET current_snapshot_id = NULL;
