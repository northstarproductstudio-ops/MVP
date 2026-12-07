"""Phase 1a/1b acceptance: prove the dimensional layer lost nothing.

Read-only. Prints a source count beside the derived count for every backfilled table and
exits non-zero on any mismatch. It picks its own check set from the schema it finds:

  before 0009  the 1a question — does every derived table match what 0008 derived it from
  after  0009  the 1b question — the maps are views now, so "derived from" is circular;
               what matters instead is that every fact resolves, nothing is orphaned, and
               the review queue holds what the crosswalk used to

    DATABASE_URL_SESSION=... python scripts/verify_dimensions.py
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

import psycopg

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from scripts.migrate import _load_env  # noqa: E402

PLATFORM_UNION = """
  SELECT company_id, platform FROM core.sellin_line     WHERE platform IS NOT NULL AND platform <> ''
  UNION SELECT company_id, platform FROM core.po_line        WHERE platform IS NOT NULL AND platform <> ''
  UNION SELECT company_id, platform FROM core.stock_snapshot WHERE platform IS NOT NULL AND platform <> ''
  UNION SELECT company_id, platform FROM core.market_daily   WHERE platform IS NOT NULL AND platform <> ''
  UNION SELECT company_id, platform FROM core.sku_crosswalk  WHERE platform IS NOT NULL AND platform <> ''
  UNION SELECT company_id, platform FROM core.customer_rule  WHERE platform IS NOT NULL AND platform <> ''
"""

CITY_UNION = """
  SELECT company_id, city FROM core.city_map
  UNION ALL SELECT company_id, city FROM core.sellin_line    WHERE city IS NOT NULL
  UNION ALL SELECT company_id, city FROM core.po_line        WHERE city IS NOT NULL
  UNION ALL SELECT company_id, city FROM core.stock_snapshot WHERE city IS NOT NULL
  UNION ALL SELECT company_id, city FROM core.market_daily   WHERE city IS NOT NULL
"""

FACILITY_UNION = """
  SELECT company_id, platform, facility FROM core.po_line        WHERE btrim(coalesce(facility,'')) <> ''
  UNION SELECT company_id, platform, facility FROM core.stock_snapshot WHERE btrim(coalesce(facility,'')) <> ''
"""

# (label, SQL counting the source, SQL counting what 0008 derived from it)
PRE_CUTOVER: list[tuple[str, str, str]] = [
    ("channel      <- distinct platform",
     f"SELECT count(*) FROM ({PLATFORM_UNION}) s",
     "SELECT count(*) FROM core.channel"),
    ("city         <- distinct canonical city",
     f"SELECT count(*) FROM (SELECT company_id, lower(btrim(city)) FROM ({CITY_UNION}) s "
     "WHERE btrim(coalesce(city,'')) <> '' GROUP BY 1,2) t",
     "SELECT count(*) FROM core.city"),
    ("city_alias   <- core.city_map",
     "SELECT count(*) FROM core.city_map WHERE btrim(coalesce(raw_city,'')) <> ''",
     "SELECT count(*) FROM core.city_alias"),
    ("product      <- core.sku_master",
     "SELECT count(*) FROM core.sku_master",
     "SELECT count(*) FROM core.product"),
    ("facility     <- distinct (platform, facility)",
     f"SELECT count(*) FROM ({FACILITY_UNION}) s",
     "SELECT count(*) FROM core.facility"),
    ("listing      <- matched core.sku_crosswalk",
     "SELECT count(*) FROM core.sku_crosswalk x JOIN core.sku_master m "
     "ON m.company_id = x.company_id AND m.sku_code = x.sku_code WHERE x.sku_code IS NOT NULL",
     "SELECT count(*) FROM core.listing"),
    ("feed_capability <- feeds present per channel",
     "SELECT count(*) FROM ("
     "  SELECT DISTINCT company_id, platform, 'sellin' f FROM core.sellin_line    WHERE platform IS NOT NULL"
     "  UNION SELECT DISTINCT company_id, platform, 'po'  FROM core.po_line        WHERE platform IS NOT NULL"
     "  UNION SELECT DISTINCT company_id, platform, 'stk' FROM core.stock_snapshot WHERE platform IS NOT NULL"
     "  UNION SELECT DISTINCT company_id, platform, 'mkt' FROM core.market_daily   WHERE platform IS NOT NULL) s",
     "SELECT count(*) FROM core.feed_capability"),
    ("customer_rule rows resolved to a channel",
     "SELECT count(*) FROM core.customer_rule",
     "SELECT count(*) FROM core.customer_rule WHERE channel_id IS NOT NULL"),
]

# After 0009 the question changes: the legacy maps are views over these tables, so the
# only thing worth counting is whether a fact can be resolved at all. Each of these must
# come out zero — a non-zero left column is a fact the dimensional layer cannot explain.
SKU_SOURCES = [("sell-in", "core.sellin_line"), ("PO", "core.po_line"),
               ("stock", "core.stock_snapshot"), ("market", "core.market_daily")]

POST_CUTOVER: list[tuple[str, str, str]] = [
    *[(f"{label} rows whose SKU has no product", f"""
       SELECT count(*) FROM {table} s WHERE s.sku_code IS NOT NULL AND btrim(s.sku_code) <> ''
         AND NOT EXISTS (SELECT 1 FROM core.product p
                         WHERE p.company_id = s.company_id AND p.sku_code = s.sku_code)""", "SELECT 0")
      for label, table in SKU_SOURCES],
    *[(f"{label} rows whose platform has no channel", f"""
       SELECT count(*) FROM {table} s WHERE s.platform IS NOT NULL AND s.platform <> ''
         AND NOT EXISTS (SELECT 1 FROM core.channel c
                         WHERE c.company_id = s.company_id AND c.channel_code = s.platform)""", "SELECT 0")
      for label, table in SKU_SOURCES],
    *[(f"{label} rows whose city has no core.city", f"""
       SELECT count(*) FROM {table} s WHERE s.city IS NOT NULL AND btrim(s.city) <> ''
         AND NOT EXISTS (SELECT 1 FROM core.city c
                         WHERE c.company_id = s.company_id AND c.city_code = lower(btrim(s.city)))""", "SELECT 0")
      for label, table in SKU_SOURCES],
    ("listings that are neither matched nor 'unmatched'",
     "SELECT count(*) FROM core.listing WHERE (product_id IS NULL) <> (match_method = 'unmatched')", "SELECT 0"),
    ("city aliases pointing at no city",
     "SELECT count(*) FROM core.city_alias a WHERE NOT EXISTS "
     "(SELECT 1 FROM core.city c WHERE c.city_id = a.city_id)", "SELECT 0"),
    ("customer rules resolved to no channel",
     "SELECT count(*) FROM core.customer_rule WHERE channel_id IS NULL", "SELECT 0"),
]

# Tables 0008 creates with no source in the current schema. Expected empty; listed so the
# report says why rather than leaving a silent zero.
EMPTY = {
    "dark_store": "no feed carries store grain",
    "dark_store_alias": "no feed carries store grain",
    "coverage": "PO cadence and lead time are not captured anywhere today",
    "assortment_exception": "no source",
    "dc_service_area": "no DC-to-city mapping is captured today",
    "supply_route": "no source",
    "pack_config": "units per case is global today (core.sku_master.case_size)",
    "allocation_rule": "one rule, defined in config/demand_plan.yaml",
}


def _scalar(conn: psycopg.Connection, sql: str) -> int:
    row = conn.execute(sql).fetchone()
    if row is None:
        raise RuntimeError(f"no row from: {sql[:60]}")
    return int(row[0])


def main() -> int:
    _load_env()
    url = os.environ.get("DATABASE_URL_SESSION")
    if not url:
        print("DATABASE_URL_SESSION is not set", file=sys.stderr)
        return 2
    bad = 0
    with psycopg.connect(url, prepare_threshold=None) as conn:
        cut = _scalar(conn, "SELECT count(*) FROM information_schema.views "
                            "WHERE table_schema='core' AND table_name='sku_crosswalk'")
        checks = POST_CUTOVER if cut else PRE_CUTOVER
        print(f"schema: {'after 0009 (cutover done)' if cut else 'before 0009 (0008 only)'}\n")
        print(f"{'mapping' if not cut else 'resolution check':<46} "
              f"{'source' if not cut else 'found':>8} {'derived' if not cut else 'allowed':>8}")
        print("-" * 64)
        for label, src_sql, dst_sql in checks:
            src = _scalar(conn, src_sql)
            dst = _scalar(conn, dst_sql)
            flag = "" if src == dst else "   MISMATCH"
            bad += src != dst
            print(f"{label:<46} {src:>8} {dst:>8}{flag}")
        print()
        for table, why in EMPTY.items():
            n = _scalar(conn, f"SELECT count(*) FROM core.{table}")  # noqa: S608
            flag = "" if n == 0 else "   UNEXPECTED ROWS"
            bad += n != 0
            print(f"core.{table:<24} {n:>8}   (empty: {why}){flag}")
        orphan = _scalar(conn,
            "SELECT count(*) FROM core.sku_crosswalk x WHERE x.sku_code IS NOT NULL AND NOT EXISTS "
            "(SELECT 1 FROM core.product p WHERE p.company_id = x.company_id AND p.sku_code = x.sku_code)")
        note = "" if cut else " (left for the phase-2 review queue)"
        if cut and orphan:
            bad += 1  # after the cutover every named SKU has a product, so this must be 0
        print(f"\ncrosswalk rows naming an SKU with no product: {orphan}{note}")
        if cut:
            queue = _scalar(conn, "SELECT count(*) FROM core.listing WHERE match_method = 'unmatched'")
            print(f"platform items awaiting a match (the review queue): {queue}")
    print("\nOK" if not bad else f"\n{bad} mismatch(es)")
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main())
