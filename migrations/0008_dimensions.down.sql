-- Reverse of 0008. Drops only what 0008 created; no pre-existing row is touched, because
-- 0008 only ever read the old tables. Safe to run on a database 0008 has been applied to.

DROP TABLE IF EXISTS core.allocation_rule;
DROP TABLE IF EXISTS core.feed_capability;
DROP TABLE IF EXISTS core.pack_config;
DROP TABLE IF EXISTS core.dark_store_alias;
DROP TABLE IF EXISTS core.city_alias;
DROP TABLE IF EXISTS core.supply_route;
DROP TABLE IF EXISTS core.dc_service_area;
DROP TABLE IF EXISTS core.assortment_exception;
DROP TABLE IF EXISTS core.coverage;
DROP TABLE IF EXISTS core.listing;
DROP TABLE IF EXISTS core.dark_store;
DROP TABLE IF EXISTS core.facility;

DROP INDEX IF EXISTS core.customer_rule_open;
ALTER TABLE core.customer_rule
  DROP CONSTRAINT IF EXISTS customer_rule_window,
  DROP COLUMN IF EXISTS channel_id,
  DROP COLUMN IF EXISTS city_id,
  DROP COLUMN IF EXISTS valid_from,
  DROP COLUMN IF EXISTS valid_to;

DROP TABLE IF EXISTS core.city;
DROP TABLE IF EXISTS core.channel;
DROP TABLE IF EXISTS core.product;

ALTER TABLE core.company
  DROP COLUMN IF EXISTS base_currency,
  DROP COLUMN IF EXISTS status,
  DROP COLUMN IF EXISTS archived_at;
