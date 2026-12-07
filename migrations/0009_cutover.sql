-- 0009 (phase 1b): make the dimensional layer the only source of truth.
--
-- 0008 added core.product / channel / city / listing / city_alias beside the legacy maps
-- and backfilled them once. That left two sources of truth, which the brief forbids. This
-- migration finishes the job: the crosswalk's review state moves into core.listing, and
-- core.sku_crosswalk and core.city_map become views over the dimensional tables so every
-- existing reader keeps working against one store. core.customer_map is dropped outright:
-- nothing ever wrote to it (the map is built in pandas at snapshot time and lives only in
-- the snapshot parquet), so it held no rows to migrate.
--
-- Facts still carry sku_code / platform / city as text. Giving them product_id /
-- channel_id / city_id is phase 2 ("facts"), not this pass.

-- -------------------------------------------------------------- listing = the crosswalk
-- A listing is "this channel sells this platform item". Whether we have matched it to one
-- of our products is a property of the listing, not a reason for it not to exist, so
-- product_id becomes nullable and the unmatched queue lives here instead of in a second
-- table. That also fixes the natural key: a platform_item_id identifies one item within a
-- channel, so product_id has no business being in the open-window unique index (with it
-- there, the same platform item could be listed against two products at once).

ALTER TABLE core.listing
  ALTER COLUMN product_id DROP NOT NULL,
  ADD COLUMN platform_name text,
  ADD COLUMN match_method  text CHECK (match_method IN ('ean', 'auto', 'manual', 'review', 'unmatched')),
  ADD COLUMN score         numeric(9,6),
  ADD COLUMN candidates    jsonb,
  ADD COLUMN confirmed_by  uuid,
  ADD COLUMN confirmed_at  timestamptz;

DROP INDEX core.listing_open;
CREATE UNIQUE INDEX listing_open ON core.listing
  (company_id, channel_id, platform_item_id) WHERE valid_to IS NULL;

-- ------------------------------------------------------------------- products for facts
-- 0008 built core.product from core.sku_master alone, but sku_code on the fact tables is
-- not constrained to the master: a SKU can be sold before anyone uploads a master row.
-- Without these, those facts have no product to resolve to in phase 2.

INSERT INTO core.product (company_id, sku_code, name, status)
SELECT s.company_id, s.sku_code, min(s.item_name), 'pending'
FROM (
  SELECT company_id, sku_code, item_name    FROM core.sellin_line    WHERE sku_code IS NOT NULL
  UNION ALL SELECT company_id, sku_code, platform_name FROM core.po_line        WHERE sku_code IS NOT NULL
  UNION ALL SELECT company_id, sku_code, platform_name FROM core.stock_snapshot WHERE sku_code IS NOT NULL
  UNION ALL SELECT company_id, sku_code, product_name  FROM core.market_daily   WHERE sku_code IS NOT NULL
  UNION ALL SELECT company_id, sku_code, platform_name FROM core.sku_crosswalk  WHERE sku_code IS NOT NULL
) s
WHERE btrim(s.sku_code) <> ''
  AND NOT EXISTS (SELECT 1 FROM core.product p
                  WHERE p.company_id = s.company_id AND p.sku_code = s.sku_code)
GROUP BY s.company_id, s.sku_code;

-- ------------------------------------------------- crosswalk rows -> listing, in full
-- 0008 carried over only rows whose sku_code matched a product. Now that every SKU has a
-- product, the rest come across too, matched or not. Nothing is left behind.

INSERT INTO core.listing (company_id, product_id, channel_id, platform_item_id, platform_name, status,
                          channel_mrp, currency, match_method, score, candidates, confirmed_by, confirmed_at)
SELECT x.company_id, p.product_id, ch.channel_id, x.platform_item_id, x.platform_name,
       CASE WHEN p.product_id IS NULL THEN 'pending' ELSE 'active' END,
       m.mrp, CASE WHEN m.mrp IS NULL THEN NULL ELSE coalesce(co.base_currency, 'INR') END,
       CASE WHEN p.product_id IS NULL THEN 'unmatched'
            WHEN coalesce(x.match_method, 'auto') = 'unmatched' THEN 'auto'
            ELSE x.match_method END,
       x.score, x.candidates, x.confirmed_by, x.confirmed_at
FROM core.sku_crosswalk x
JOIN core.channel ch        ON ch.company_id = x.company_id AND ch.channel_code = x.platform
LEFT JOIN core.product p    ON p.company_id  = x.company_id AND p.sku_code      = x.sku_code
LEFT JOIN core.sku_master m ON m.company_id  = x.company_id AND m.sku_code      = x.sku_code
LEFT JOIN core.company co   ON co.company_id = x.company_id
ON CONFLICT (company_id, channel_id, platform_item_id) WHERE valid_to IS NULL DO NOTHING;

-- Rows 0008 already created carry no review state; fill it in from the crosswalk.
UPDATE core.listing l
SET platform_name = x.platform_name,
    match_method  = CASE WHEN coalesce(x.match_method, 'auto') = 'unmatched' THEN 'auto'
                         ELSE coalesce(x.match_method, 'auto') END,
    score         = x.score,
    candidates    = x.candidates,
    confirmed_by  = x.confirmed_by,
    confirmed_at  = x.confirmed_at
FROM core.sku_crosswalk x
JOIN core.channel ch ON ch.company_id = x.company_id AND ch.channel_code = x.platform
WHERE l.company_id = x.company_id
  AND l.channel_id = ch.channel_id
  AND l.platform_item_id = x.platform_item_id
  AND l.valid_to IS NULL
  AND l.match_method IS NULL
  AND l.product_id IS NOT NULL;

-- Any listing still without a match_method predates the crosswalk; call it what it is.
UPDATE core.listing SET match_method = 'auto' WHERE match_method IS NULL AND product_id IS NOT NULL;
UPDATE core.listing SET match_method = 'unmatched' WHERE match_method IS NULL;

-- Now that every row is normalised, pin the rule: no product means unmatched, and nothing
-- else may claim to be unmatched. This is what stops an unresolved item being silently
-- dropped instead of landing in the review queue.
ALTER TABLE core.listing
  ADD CONSTRAINT listing_matched CHECK ((product_id IS NULL) = (match_method = 'unmatched'));

-- ------------------------------------------------------------------- customer_rule names
-- ord and match were reserved-word-adjacent shorthand; the brief names them precedence and
-- match_type. The CHECK constraint follows the rename automatically.

ALTER TABLE core.customer_rule RENAME COLUMN ord   TO precedence;
ALTER TABLE core.customer_rule RENAME COLUMN match TO match_type;

-- ------------------------------------------------------------ legacy maps become views
-- Same names, same columns, so worker/repo.py load_table and the API read them unchanged.
-- security_invoker = true makes the base tables' RLS policies apply as the querying role,
-- which is what keeps tenant isolation intact through a view (needs PG 15+; Supabase is 16).

DROP TABLE core.sku_crosswalk;
DROP TABLE core.city_map;
DROP TABLE core.customer_map;

CREATE VIEW core.sku_crosswalk WITH (security_invoker = true) AS
SELECT l.listing_id AS id, l.company_id, l.created_at,
       ch.channel_code AS platform, l.platform_item_id, l.platform_name,
       p.sku_code, l.match_method, l.score, l.candidates, l.confirmed_by, l.confirmed_at
FROM core.listing l
JOIN core.channel ch     ON ch.channel_id = l.channel_id
LEFT JOIN core.product p ON p.product_id  = l.product_id
WHERE l.valid_to IS NULL;

CREATE VIEW core.city_map WITH (security_invoker = true) AS
SELECT a.city_alias_id AS id, a.company_id, a.created_at,
       a.raw_value AS raw_city, c.name AS city, a.source
FROM core.city_alias a
JOIN core.city c ON c.city_id = a.city_id
WHERE a.valid_to IS NULL;

GRANT SELECT ON core.sku_crosswalk, core.city_map TO app_api;
