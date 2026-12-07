-- 0008 (phase 1a): the dimensional layer — masters, effective-dated links and feed config.
--
-- Additive only. Nothing existing is dropped or renamed, so steps 1-11 and the API keep
-- reading core.sellin_line.sku_code / .platform / .city exactly as before. Phase 1b cuts
-- the pipeline over to these surrogate keys and retires core.city_map, core.customer_map
-- and core.sku_crosswalk; until then both forms coexist and the backfill below keeps the
-- new tables in step with the old ones at migration time only.
--
-- company_id is the principal. There is no separate principal table and no principal_id:
-- core.company is the principal, so the brief's "every master carries principal_id" is
-- satisfied by the company_id every table here already carries, and the brief's global
-- uniqueness on channel_code / city_code becomes uniqueness per company.
--
-- Status and kind columns are text + CHECK, matching 0002-0004, not Postgres enums.

-- ---------------------------------------------------------------- principal (= company)

ALTER TABLE core.company
  ADD COLUMN base_currency text NOT NULL DEFAULT 'INR',
  ADD COLUMN status        text NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'suspended', 'closed')),
  ADD COLUMN archived_at   timestamptz;

-- ---------------------------------------------------------------------------- masters

CREATE TABLE core.product (
  product_id             uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  company_id             uuid NOT NULL,
  created_at             timestamptz NOT NULL DEFAULT now(),
  sku_code               text NOT NULL,
  name                   text,
  brand                  text,
  category               text,
  pack_description       text,
  default_units_per_case integer,
  shelf_life_days        integer,
  successor_product_id   uuid REFERENCES core.product(product_id),
  status                 text NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'discontinued', 'pending')),
  archived_at            timestamptz,
  UNIQUE (company_id, sku_code)
);
CREATE INDEX ON core.product (company_id, status);

CREATE TABLE core.channel (
  channel_id         uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  company_id         uuid NOT NULL,
  created_at         timestamptz NOT NULL DEFAULT now(),
  channel_code       text NOT NULL,
  name               text,
  po_model           text CHECK (po_model IN ('push', 'pull', 'consignment', 'marketplace', 'internal')),
  settlement_terms   text,
  case_rounding_rule text NOT NULL DEFAULT 'nearest' CHECK (case_rounding_rule IN ('up', 'down', 'nearest', 'none')),
  status             text NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'paused', 'closed')),
  archived_at        timestamptz,
  UNIQUE (company_id, channel_code)
);

CREATE TABLE core.city (
  city_id     uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  company_id  uuid NOT NULL,
  created_at  timestamptz NOT NULL DEFAULT now(),
  city_code   text NOT NULL,
  name        text NOT NULL,
  tier        text CHECK (tier IN ('metro', 'tier1', 'tier2', 'tier3', 'other')),
  status      text NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'inactive')),
  archived_at timestamptz,
  UNIQUE (company_id, city_code)
);

CREATE TABLE core.facility (
  facility_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  company_id  uuid NOT NULL,
  created_at  timestamptz NOT NULL DEFAULT now(),
  kind        text NOT NULL CHECK (kind IN ('plant', 'warehouse', 'third_party', 'channel_dc')),
  owner       text NOT NULL CHECK (owner IN ('own', 'channel')),
  channel_id  uuid REFERENCES core.channel(channel_id),
  city_id     uuid REFERENCES core.city(city_id),
  name        text NOT NULL,
  code        text,
  status      text NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'inactive')),
  archived_at timestamptz,
  CHECK ((owner = 'channel') = (channel_id IS NOT NULL))
);
CREATE UNIQUE INDEX facility_company_channel_code ON core.facility
  (company_id, coalesce(channel_id, '00000000-0000-0000-0000-000000000000'::uuid), code)
  WHERE code IS NOT NULL;
CREATE INDEX ON core.facility (company_id, city_id);

-- city_id is nullable: a store is created on first sighting, before its city resolves.
-- An unresolved store is a review-queue item (phase 2), never a dropped row.
CREATE TABLE core.dark_store (
  dark_store_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  company_id    uuid NOT NULL,
  created_at    timestamptz NOT NULL DEFAULT now(),
  channel_id    uuid NOT NULL REFERENCES core.channel(channel_id),
  city_id       uuid REFERENCES core.city(city_id),
  raw_name      text NOT NULL,
  lifecycle     text NOT NULL DEFAULT 'active' CHECK (lifecycle IN ('active', 'dormant', 'closed')),
  first_seen    date,
  last_seen     date,
  UNIQUE (company_id, channel_id, raw_name)
);
CREATE INDEX ON core.dark_store (company_id, city_id);

-- ------------------------------------------------------------------------------- links
-- Every link carries valid_from / valid_to (null = open) and a surrogate key. The natural
-- key is enforced by a partial unique index over open windows only, per the brief. Note
-- this does not stop two *closed* windows overlapping; an exclusion constraint over a
-- daterange (needs btree_gist) would. Left as the brief specifies it.

CREATE TABLE core.listing (
  listing_id             uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  company_id             uuid NOT NULL,
  created_at             timestamptz NOT NULL DEFAULT now(),
  product_id             uuid NOT NULL REFERENCES core.product(product_id),
  channel_id             uuid NOT NULL REFERENCES core.channel(channel_id),
  platform_item_id       text NOT NULL,
  status                 text NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'delisted', 'pending')),
  channel_mrp            numeric(14,2),
  currency               text,
  units_per_case_override integer,
  valid_from             date NOT NULL DEFAULT CURRENT_DATE,
  valid_to               date,
  CHECK (valid_to IS NULL OR valid_to > valid_from),
  CHECK (channel_mrp IS NULL OR currency IS NOT NULL)
);
CREATE UNIQUE INDEX listing_open ON core.listing
  (company_id, product_id, channel_id, platform_item_id) WHERE valid_to IS NULL;
CREATE INDEX ON core.listing (company_id, channel_id, platform_item_id);

CREATE TABLE core.coverage (
  coverage_id    uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  company_id     uuid NOT NULL,
  created_at     timestamptz NOT NULL DEFAULT now(),
  channel_id     uuid NOT NULL REFERENCES core.channel(channel_id),
  city_id        uuid NOT NULL REFERENCES core.city(city_id),
  po_cadence     text CHECK (po_cadence IN ('daily', 'twice_weekly', 'weekly', 'fortnightly', 'monthly', 'adhoc')),
  lead_time_days integer,
  live_from      date,
  valid_from     date NOT NULL DEFAULT CURRENT_DATE,
  valid_to       date,
  CHECK (valid_to IS NULL OR valid_to > valid_from)
);
CREATE UNIQUE INDEX coverage_open ON core.coverage (company_id, channel_id, city_id) WHERE valid_to IS NULL;

CREATE TABLE core.assortment_exception (
  assortment_exception_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  company_id              uuid NOT NULL,
  created_at              timestamptz NOT NULL DEFAULT now(),
  product_id              uuid NOT NULL REFERENCES core.product(product_id),
  channel_id              uuid NOT NULL REFERENCES core.channel(channel_id),
  city_id                 uuid NOT NULL REFERENCES core.city(city_id),
  reason                  text,
  valid_from              date NOT NULL DEFAULT CURRENT_DATE,
  valid_to                date,
  CHECK (valid_to IS NULL OR valid_to > valid_from)
);
CREATE UNIQUE INDEX assortment_exception_open ON core.assortment_exception
  (company_id, product_id, channel_id, city_id) WHERE valid_to IS NULL;

CREATE TABLE core.dc_service_area (
  dc_service_area_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  company_id         uuid NOT NULL,
  created_at         timestamptz NOT NULL DEFAULT now(),
  facility_id        uuid NOT NULL REFERENCES core.facility(facility_id),
  city_id            uuid NOT NULL REFERENCES core.city(city_id),
  valid_from         date NOT NULL DEFAULT CURRENT_DATE,
  valid_to           date,
  CHECK (valid_to IS NULL OR valid_to > valid_from)
);
CREATE UNIQUE INDEX dc_service_area_open ON core.dc_service_area (company_id, facility_id, city_id) WHERE valid_to IS NULL;

CREATE TABLE core.supply_route (
  supply_route_id  uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  company_id       uuid NOT NULL,
  created_at       timestamptz NOT NULL DEFAULT now(),
  from_facility_id uuid NOT NULL REFERENCES core.facility(facility_id),
  to_facility_id   uuid NOT NULL REFERENCES core.facility(facility_id),
  lead_time_days   integer,
  moq_cases        integer,
  transport_mode   text CHECK (transport_mode IN ('road', 'rail', 'air', 'sea')),
  valid_from       date NOT NULL DEFAULT CURRENT_DATE,
  valid_to         date,
  CHECK (from_facility_id <> to_facility_id),
  CHECK (valid_to IS NULL OR valid_to > valid_from)
);
CREATE UNIQUE INDEX supply_route_open ON core.supply_route (company_id, from_facility_id, to_facility_id) WHERE valid_to IS NULL;

CREATE TABLE core.city_alias (
  city_alias_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  company_id    uuid NOT NULL,
  created_at    timestamptz NOT NULL DEFAULT now(),
  raw_value     text NOT NULL,
  city_id       uuid NOT NULL REFERENCES core.city(city_id),
  source        text NOT NULL DEFAULT 'user' CHECK (source IN ('seed', 'user', 'agent')),
  valid_from    date NOT NULL DEFAULT CURRENT_DATE,
  valid_to      date,
  CHECK (valid_to IS NULL OR valid_to > valid_from)
);
CREATE UNIQUE INDEX city_alias_open ON core.city_alias (company_id, raw_value) WHERE valid_to IS NULL;

CREATE TABLE core.dark_store_alias (
  dark_store_alias_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  company_id          uuid NOT NULL,
  created_at          timestamptz NOT NULL DEFAULT now(),
  raw_value           text NOT NULL,
  channel_id          uuid NOT NULL REFERENCES core.channel(channel_id),
  dark_store_id       uuid REFERENCES core.dark_store(dark_store_id),
  valid_from          date NOT NULL DEFAULT CURRENT_DATE,
  valid_to            date,
  CHECK (valid_to IS NULL OR valid_to > valid_from)
);
CREATE UNIQUE INDEX dark_store_alias_open ON core.dark_store_alias (company_id, raw_value, channel_id) WHERE valid_to IS NULL;

CREATE TABLE core.pack_config (
  pack_config_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  company_id     uuid NOT NULL,
  created_at     timestamptz NOT NULL DEFAULT now(),
  product_id     uuid NOT NULL REFERENCES core.product(product_id),
  channel_id     uuid NOT NULL REFERENCES core.channel(channel_id),
  units_per_case integer NOT NULL,
  rounding_rule  text NOT NULL DEFAULT 'nearest' CHECK (rounding_rule IN ('up', 'down', 'nearest', 'none')),
  valid_from     date NOT NULL DEFAULT CURRENT_DATE,
  valid_to       date,
  CHECK (valid_to IS NULL OR valid_to > valid_from)
);
CREATE UNIQUE INDEX pack_config_open ON core.pack_config (company_id, product_id, channel_id) WHERE valid_to IS NULL;

-- core.customer_rule already exists (ord = precedence, match = match type, pattern,
-- platform). Reshaped in place rather than replaced: columns added, nothing renamed, so
-- worker/snapshots.py keeps working. The rename to precedence / match_type is phase 1b.
ALTER TABLE core.customer_rule
  ADD COLUMN channel_id uuid REFERENCES core.channel(channel_id),
  ADD COLUMN city_id    uuid REFERENCES core.city(city_id),
  ADD COLUMN valid_from date NOT NULL DEFAULT CURRENT_DATE,
  ADD COLUMN valid_to   date,
  ADD CONSTRAINT customer_rule_window CHECK (valid_to IS NULL OR valid_to > valid_from);
CREATE UNIQUE INDEX customer_rule_open ON core.customer_rule (company_id, pattern) WHERE valid_to IS NULL;

-- ------------------------------------------------------------------------------ config
-- meta.parameter_version from the brief is meta.config_version (0004): same key, same
-- content jsonb, same created_at / created_by, plus sha256 and parent_id. Not duplicated.

CREATE TABLE core.feed_capability (
  feed_capability_id   uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  company_id           uuid NOT NULL,
  created_at           timestamptz NOT NULL DEFAULT now(),
  channel_id           uuid NOT NULL REFERENCES core.channel(channel_id),
  feed_type            text NOT NULL CHECK (feed_type IN ('sellin', 'po', 'stock', 'market')),
  carries_price        boolean NOT NULL DEFAULT false,
  carries_presence     boolean NOT NULL DEFAULT false,
  carries_stock_status boolean NOT NULL DEFAULT false,
  carries_store_grain  boolean NOT NULL DEFAULT false,
  UNIQUE (company_id, channel_id, feed_type)
);

CREATE TABLE core.allocation_rule (
  rule_id    uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  company_id uuid NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  name       text NOT NULL,
  method     text NOT NULL CHECK (method IN ('city_share', 'equal', 'dc_service_area', 'manual')),
  version    integer NOT NULL DEFAULT 1,
  active     boolean NOT NULL DEFAULT false,
  UNIQUE (company_id, name, version)
);
CREATE UNIQUE INDEX allocation_rule_one_active ON core.allocation_rule (company_id) WHERE active;

-- ----------------------------------------------------------------------------- backfill
-- Every new row is derived from data already in core.*. Nothing is invented: a dimension
-- exists only where a fact, a map or a rule already names it. Tables with no source in the
-- current schema (dark_store, dark_store_alias, coverage, assortment_exception,
-- dc_service_area, supply_route, pack_config, allocation_rule) are created empty.

INSERT INTO core.channel (company_id, channel_code, name)
SELECT company_id, platform, initcap(replace(platform, '_', ' '))
FROM (
  SELECT company_id, platform FROM core.sellin_line     WHERE platform IS NOT NULL AND platform <> ''
  UNION SELECT company_id, platform FROM core.po_line        WHERE platform IS NOT NULL AND platform <> ''
  UNION SELECT company_id, platform FROM core.stock_snapshot WHERE platform IS NOT NULL AND platform <> ''
  UNION SELECT company_id, platform FROM core.market_daily   WHERE platform IS NOT NULL AND platform <> ''
  UNION SELECT company_id, platform FROM core.sku_crosswalk  WHERE platform IS NOT NULL AND platform <> ''
  UNION SELECT company_id, platform FROM core.customer_map   WHERE platform IS NOT NULL AND platform <> ''
  UNION SELECT company_id, platform FROM core.customer_rule  WHERE platform IS NOT NULL AND platform <> ''
) s;

INSERT INTO core.city (company_id, city_code, name)
SELECT company_id, lower(btrim(city)), min(btrim(city))
FROM (
  SELECT company_id, city FROM core.city_map
  UNION ALL SELECT company_id, city FROM core.sellin_line     WHERE city IS NOT NULL
  UNION ALL SELECT company_id, city FROM core.po_line         WHERE city IS NOT NULL
  UNION ALL SELECT company_id, city FROM core.stock_snapshot  WHERE city IS NOT NULL
  UNION ALL SELECT company_id, city FROM core.market_daily    WHERE city IS NOT NULL
) s
WHERE btrim(coalesce(city, '')) <> ''
GROUP BY company_id, lower(btrim(city));

-- The existing city_map is (raw_city -> city text). Aliases carry over as open windows;
-- a raw value that already equals a canonical city name becomes an identity alias too,
-- which is what the pipeline's current coalesce(city, ship_city_raw) effectively does.
INSERT INTO core.city_alias (company_id, raw_value, city_id, source)
SELECT m.company_id, m.raw_city, c.city_id, m.source
FROM core.city_map m
JOIN core.city c ON c.company_id = m.company_id AND c.city_code = lower(btrim(m.city))
WHERE btrim(coalesce(m.raw_city, '')) <> ''
ON CONFLICT DO NOTHING;

INSERT INTO core.product (company_id, sku_code, name, category, pack_description, default_units_per_case)
SELECT company_id, sku_code, item_name, plan_category, pack_size, case_size
FROM core.sku_master;

-- Facilities seen in PO and stock feeds are channel-owned DCs. city_id is whatever the
-- feed's resolved city column already held; null where it never resolved.
INSERT INTO core.facility (company_id, kind, owner, channel_id, city_id, name, code)
SELECT s.company_id, 'channel_dc', 'channel', ch.channel_id, c.city_id, s.facility, s.facility
FROM (
  SELECT company_id, platform, facility, min(city) AS city
  FROM (
    SELECT company_id, platform, facility, city FROM core.po_line        WHERE btrim(coalesce(facility, '')) <> ''
    UNION ALL
    SELECT company_id, platform, facility, city FROM core.stock_snapshot WHERE btrim(coalesce(facility, '')) <> ''
  ) f
  GROUP BY company_id, platform, facility
) s
JOIN core.channel ch ON ch.company_id = s.company_id AND ch.channel_code = s.platform
LEFT JOIN core.city c ON c.company_id = s.company_id AND c.city_code = lower(btrim(s.city));

-- A confirmed crosswalk row is a listing. Unmatched / review rows have no product to
-- point at, so they stay in core.sku_crosswalk as phase-2 review-queue input.
INSERT INTO core.listing (company_id, product_id, channel_id, platform_item_id, status, channel_mrp, currency)
SELECT x.company_id, p.product_id, ch.channel_id, x.platform_item_id, 'active',
       m.mrp, CASE WHEN m.mrp IS NULL THEN NULL ELSE coalesce(co.base_currency, 'INR') END
FROM core.sku_crosswalk x
JOIN core.channel ch ON ch.company_id = x.company_id AND ch.channel_code = x.platform
JOIN core.product p  ON p.company_id  = x.company_id AND p.sku_code     = x.sku_code
LEFT JOIN core.sku_master m ON m.company_id = x.company_id AND m.sku_code = x.sku_code
LEFT JOIN core.company co   ON co.company_id = x.company_id
WHERE x.sku_code IS NOT NULL
ON CONFLICT DO NOTHING;

UPDATE core.customer_rule r
SET channel_id = ch.channel_id
FROM core.channel ch
WHERE ch.company_id = r.company_id AND ch.channel_code = r.platform;

-- Capability is a property of what a channel's feeds actually carry. Rows are written
-- only for feeds that exist for that channel; the flags follow the adapters in
-- config/seed/file_types.yaml. No feed in the library carries store grain.
INSERT INTO core.feed_capability (company_id, channel_id, feed_type, carries_price, carries_presence,
                                  carries_stock_status, carries_store_grain)
SELECT f.company_id, ch.channel_id, f.feed_type,
       f.feed_type IN ('sellin', 'po', 'market'),
       f.feed_type = 'market',
       f.feed_type = 'stock',
       false
FROM (
  SELECT DISTINCT company_id, platform, 'sellin' AS feed_type FROM core.sellin_line    WHERE platform IS NOT NULL
  UNION SELECT DISTINCT company_id, platform, 'po'            FROM core.po_line        WHERE platform IS NOT NULL
  UNION SELECT DISTINCT company_id, platform, 'stock'         FROM core.stock_snapshot WHERE platform IS NOT NULL
  UNION SELECT DISTINCT company_id, platform, 'market'        FROM core.market_daily   WHERE platform IS NOT NULL
) f
JOIN core.channel ch ON ch.company_id = f.company_id AND ch.channel_code = f.platform
ON CONFLICT DO NOTHING;

-- ---------------------------------------------------------------------------------- RLS
-- Same policy shape as 0005, applied to the tables this migration adds.

DO $$
DECLARE
  n text;
  fqn text;
  new_tables text[] := ARRAY['product', 'channel', 'city', 'facility', 'dark_store', 'listing',
                             'coverage', 'assortment_exception', 'dc_service_area', 'supply_route',
                             'city_alias', 'dark_store_alias', 'pack_config', 'feed_capability',
                             'allocation_rule'];
BEGIN
  FOREACH n IN ARRAY new_tables LOOP
    fqn := format('core.%I', n);
    EXECUTE format('ALTER TABLE %s ENABLE ROW LEVEL SECURITY', fqn);
    EXECUTE format('GRANT SELECT, INSERT, UPDATE ON %s TO app_api', fqn);
    EXECUTE format('DROP POLICY IF EXISTS tenant_isolation ON %s', fqn);
    EXECUTE format($p$CREATE POLICY tenant_isolation ON %s TO app_api
      USING (company_id = meta.current_company())
      WITH CHECK (company_id = meta.current_company())$p$, fqn);
  END LOOP;
END$$;
