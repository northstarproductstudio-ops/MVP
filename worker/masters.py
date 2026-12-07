"""Keep the dimensional masters in step with what the facts actually name.

0008 backfilled core.channel / city / product / facility / feed_capability once, at
migration time. That is only correct until the next import names a platform, city or SKU
nobody has seen. ``sync`` re-derives the same rows from the current facts and inserts what
is missing, so the masters are a live projection rather than a frozen copy.

Insert-only by design: a master that no fact mentions any more is not deleted, it is left
alone (archiving is a user decision, not an import side effect), and an existing row is
never overwritten, so a name or tier someone edited in the app survives the next import.
"""

from __future__ import annotations

from typing import Any

import psycopg

CHANNEL_SQL = """
INSERT INTO core.channel (company_id, channel_code, name)
SELECT company_id, platform, initcap(replace(platform, '_', ' '))
FROM (
  SELECT company_id, platform FROM core.sellin_line     WHERE platform IS NOT NULL AND platform <> ''
  UNION SELECT company_id, platform FROM core.po_line        WHERE platform IS NOT NULL AND platform <> ''
  UNION SELECT company_id, platform FROM core.stock_snapshot WHERE platform IS NOT NULL AND platform <> ''
  UNION SELECT company_id, platform FROM core.market_daily   WHERE platform IS NOT NULL AND platform <> ''
  UNION SELECT company_id, platform FROM core.customer_rule  WHERE platform IS NOT NULL AND platform <> ''
) s
WHERE company_id = %(cid)s
ON CONFLICT (company_id, channel_code) DO NOTHING
"""

CITY_SQL = """
INSERT INTO core.city (company_id, city_code, name)
SELECT company_id, lower(btrim(city)), min(btrim(city))
FROM (
  SELECT company_id, city FROM core.sellin_line     WHERE city IS NOT NULL
  UNION ALL SELECT company_id, city FROM core.po_line        WHERE city IS NOT NULL
  UNION ALL SELECT company_id, city FROM core.stock_snapshot WHERE city IS NOT NULL
  UNION ALL SELECT company_id, city FROM core.market_daily   WHERE city IS NOT NULL
) s
WHERE company_id = %(cid)s AND btrim(coalesce(city, '')) <> ''
GROUP BY company_id, lower(btrim(city))
ON CONFLICT (company_id, city_code) DO NOTHING
"""

# Deliberately not synced: an identity alias (city name -> itself) for every city. It would
# be free to generate, but resolve_city also matches an alias as whole words inside a longer
# raw value, so a new alias can change how existing raw values resolve. That is a product
# decision for the review queue, not a side effect of the cutover.

# status 'pending' marks a SKU seen in a feed that the sku_master does not carry; a row
# from the master is 'active'. Either way the product exists, so the fact can resolve.
PRODUCT_SQL = """
INSERT INTO core.product (company_id, sku_code, name, category, pack_description,
                          default_units_per_case, status)
SELECT s.company_id, s.sku_code, min(s.name), min(s.category), min(s.pack_description),
       min(s.units), CASE WHEN bool_or(s.from_master) THEN 'active' ELSE 'pending' END
FROM (
  SELECT company_id, sku_code, item_name AS name, plan_category AS category, pack_size AS pack_description,
         case_size AS units, true AS from_master
  FROM core.sku_master WHERE sku_code IS NOT NULL
  UNION ALL
  SELECT company_id, sku_code, item_name, NULL, NULL, NULL, false FROM core.sellin_line    WHERE sku_code IS NOT NULL
  UNION ALL
  SELECT company_id, sku_code, platform_name, NULL, NULL, NULL, false FROM core.po_line        WHERE sku_code IS NOT NULL
  UNION ALL
  SELECT company_id, sku_code, platform_name, NULL, NULL, NULL, false FROM core.stock_snapshot WHERE sku_code IS NOT NULL
  UNION ALL
  SELECT company_id, sku_code, product_name, category, pack_size, NULL, false FROM core.market_daily WHERE sku_code IS NOT NULL
) s
WHERE s.company_id = %(cid)s AND btrim(s.sku_code) <> ''
  AND NOT EXISTS (SELECT 1 FROM core.product p WHERE p.company_id = s.company_id AND p.sku_code = s.sku_code)
GROUP BY s.company_id, s.sku_code
"""

FACILITY_SQL = """
INSERT INTO core.facility (company_id, kind, owner, channel_id, city_id, name, code)
SELECT s.company_id, 'channel_dc', 'channel', ch.channel_id, c.city_id, s.facility, s.facility
FROM (
  SELECT company_id, platform, facility, min(city) AS city
  FROM (
    SELECT company_id, platform, facility, city FROM core.po_line        WHERE btrim(coalesce(facility, '')) <> ''
    UNION ALL
    SELECT company_id, platform, facility, city FROM core.stock_snapshot WHERE btrim(coalesce(facility, '')) <> ''
  ) f
  WHERE company_id = %(cid)s
  GROUP BY company_id, platform, facility
) s
JOIN core.channel ch   ON ch.company_id = s.company_id AND ch.channel_code = s.platform
LEFT JOIN core.city c  ON c.company_id  = s.company_id AND c.city_code     = lower(btrim(s.city))
WHERE NOT EXISTS (SELECT 1 FROM core.facility x
                  WHERE x.company_id = s.company_id AND x.channel_id = ch.channel_id AND x.code = s.facility)
"""

FEED_SQL = """
INSERT INTO core.feed_capability (company_id, channel_id, feed_type, carries_price, carries_presence,
                                  carries_stock_status, carries_store_grain)
SELECT f.company_id, ch.channel_id, f.feed_type,
       f.feed_type IN ('sellin', 'po', 'market'), f.feed_type = 'market', f.feed_type = 'stock', false
FROM (
  SELECT DISTINCT company_id, platform, 'sellin' AS feed_type FROM core.sellin_line    WHERE platform IS NOT NULL
  UNION SELECT DISTINCT company_id, platform, 'po'            FROM core.po_line        WHERE platform IS NOT NULL
  UNION SELECT DISTINCT company_id, platform, 'stock'         FROM core.stock_snapshot WHERE platform IS NOT NULL
  UNION SELECT DISTINCT company_id, platform, 'market'        FROM core.market_daily   WHERE platform IS NOT NULL
) f
JOIN core.channel ch ON ch.company_id = f.company_id AND ch.channel_code = f.platform
WHERE f.company_id = %(cid)s
ON CONFLICT (company_id, channel_id, feed_type) DO NOTHING
"""

# Order matters: channel and city before anything that points at them.
STEPS = (("channel", CHANNEL_SQL), ("city", CITY_SQL), ("product", PRODUCT_SQL),
         ("facility", FACILITY_SQL), ("feed_capability", FEED_SQL))


def sync(conn: psycopg.Connection[Any], company_id: str) -> dict[str, int]:
    """Create the masters the company's facts name but the dimension tables lack."""
    added: dict[str, int] = {}
    with conn.transaction():
        for name, stmt in STEPS:
            added[name] = conn.execute(stmt, {"cid": company_id}).rowcount
    return added
