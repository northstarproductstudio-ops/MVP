-- Reverse 0009: rebuild core.sku_crosswalk / core.city_map / core.customer_map as tables
-- from the dimensional layer, and put core.listing back the way 0008 left it.
--
-- Not loss-free in two respects, stated plainly:
--
--   * Products 0009 created for SKUs the sku_master never carried, and listings for
--     crosswalk rows that had no product before, stay behind in core.product /
--     core.listing. Reverting 0008 afterwards drops them.
--   * Only open listings come back. core.sku_crosswalk has no validity window, so a
--     listing someone archived has nowhere to land and is left behind — going back loses
--     the fact that the item was ever listed, not just that it no longer is.

DROP VIEW core.sku_crosswalk;
DROP VIEW core.city_map;

CREATE TABLE core.sku_crosswalk (
  id                uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  company_id        uuid NOT NULL,
  created_at        timestamptz NOT NULL DEFAULT now(),
  platform          text NOT NULL,
  platform_item_id  text NOT NULL,
  platform_name     text,
  sku_code          text,
  match_method      text CHECK (match_method IN ('ean', 'auto', 'manual', 'review', 'unmatched')),
  score             numeric(9,6),
  candidates        jsonb,
  confirmed_by      uuid,
  confirmed_at      timestamptz,
  UNIQUE (company_id, platform, platform_item_id)
);

INSERT INTO core.sku_crosswalk (id, company_id, created_at, platform, platform_item_id, platform_name,
                                sku_code, match_method, score, candidates, confirmed_by, confirmed_at)
SELECT l.listing_id, l.company_id, l.created_at, ch.channel_code, l.platform_item_id, l.platform_name,
       p.sku_code, l.match_method, l.score, l.candidates, l.confirmed_by, l.confirmed_at
FROM core.listing l
JOIN core.channel ch     ON ch.channel_id = l.channel_id
LEFT JOIN core.product p ON p.product_id  = l.product_id
WHERE l.valid_to IS NULL;

CREATE TABLE core.city_map (
  id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  company_id  uuid NOT NULL,
  created_at  timestamptz NOT NULL DEFAULT now(),
  raw_city    text NOT NULL,
  city        text NOT NULL,
  source      text NOT NULL CHECK (source IN ('seed', 'user')),
  UNIQUE (company_id, raw_city)
);

INSERT INTO core.city_map (id, company_id, created_at, raw_city, city, source)
SELECT a.city_alias_id, a.company_id, a.created_at, a.raw_value, c.name,
       CASE WHEN a.source = 'seed' THEN 'seed' ELSE 'user' END
FROM core.city_alias a
JOIN core.city c ON c.city_id = a.city_id
WHERE a.valid_to IS NULL;

CREATE TABLE core.customer_map (
  id             uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  company_id     uuid NOT NULL,
  created_at     timestamptz NOT NULL DEFAULT now(),
  customer_name  text NOT NULL,
  platform       text NOT NULL,
  rule           text,
  UNIQUE (company_id, customer_name)
);

ALTER TABLE core.customer_rule RENAME COLUMN precedence TO ord;
ALTER TABLE core.customer_rule RENAME COLUMN match_type TO match;

ALTER TABLE core.listing DROP CONSTRAINT listing_matched;
DELETE FROM core.listing WHERE product_id IS NULL;
ALTER TABLE core.listing
  DROP COLUMN platform_name,
  DROP COLUMN match_method,
  DROP COLUMN score,
  DROP COLUMN candidates,
  DROP COLUMN confirmed_by,
  DROP COLUMN confirmed_at,
  ALTER COLUMN product_id SET NOT NULL;

DROP INDEX core.listing_open;
CREATE UNIQUE INDEX listing_open ON core.listing
  (company_id, product_id, channel_id, platform_item_id) WHERE valid_to IS NULL;

ALTER TABLE core.sku_crosswalk ENABLE ROW LEVEL SECURITY;
ALTER TABLE core.city_map      ENABLE ROW LEVEL SECURITY;
ALTER TABLE core.customer_map  ENABLE ROW LEVEL SECURITY;
GRANT SELECT, INSERT, UPDATE, DELETE ON core.sku_crosswalk, core.city_map, core.customer_map TO app_api;  -- as 0005 had them
CREATE POLICY tenant_isolation ON core.sku_crosswalk TO app_api
  USING (company_id = meta.current_company()) WITH CHECK (company_id = meta.current_company());
CREATE POLICY tenant_isolation ON core.city_map TO app_api
  USING (company_id = meta.current_company()) WITH CHECK (company_id = meta.current_company());
CREATE POLICY tenant_isolation ON core.customer_map TO app_api
  USING (company_id = meta.current_company()) WITH CHECK (company_id = meta.current_company());
