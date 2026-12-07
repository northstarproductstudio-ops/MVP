"""Resolution: turn the text a feed carries into the links a plan can be built on.

The importer writes facts with the vendor's own strings — platform, city, facility,
sku_code. Resolution maps each to a surrogate key through the masters and the alias
tables, and parks whatever it cannot map:

    sell-in   customer_rule -> channel, city_alias -> city, sku_code -> product
    PO/stock  platform -> channel, facility -> facility, city_alias -> city, item -> product
    market    platform -> channel, store name -> dark_store, item -> product

A row whose link does not exist is never dropped. It keeps its place in the fact table
with a null id and gains a raw.quarantine_row saying which step failed, so the review
queue can act on it and a later re-resolve can clear it (invariant 9).
"""

from __future__ import annotations

from typing import Any

import psycopg

from core.logging import get_logger

log = get_logger(__name__)

# (fact table, column to set, SQL that finds the id). Order matters: facility and the
# market store both need channel_id, so channel is resolved first.
LINKS: list[tuple[str, str, str]] = [
    ("sellin_line", "channel_id",
     "UPDATE core.sellin_line s SET channel_id = c.channel_id FROM core.channel c "
     "WHERE c.company_id = s.company_id AND c.channel_code = s.platform "
     "AND s.channel_id IS DISTINCT FROM c.channel_id {scope}"),
    ("sellin_line", "city_id",
     "UPDATE core.sellin_line s SET city_id = c.city_id FROM core.city c "
     "WHERE c.company_id = s.company_id AND c.city_code = lower(btrim(s.city)) "
     "AND s.city_id IS DISTINCT FROM c.city_id {scope}"),
    ("sellin_line", "product_id",
     "UPDATE core.sellin_line s SET product_id = p.product_id FROM core.product p "
     "WHERE p.company_id = s.company_id AND p.sku_code = s.sku_code "
     "AND s.product_id IS DISTINCT FROM p.product_id {scope}"),
    ("po_line", "channel_id",
     "UPDATE core.po_line s SET channel_id = c.channel_id FROM core.channel c "
     "WHERE c.company_id = s.company_id AND c.channel_code = s.platform "
     "AND s.channel_id IS DISTINCT FROM c.channel_id {scope}"),
    ("po_line", "city_id",
     "UPDATE core.po_line s SET city_id = c.city_id FROM core.city c "
     "WHERE c.company_id = s.company_id AND c.city_code = lower(btrim(s.city)) "
     "AND s.city_id IS DISTINCT FROM c.city_id {scope}"),
    ("po_line", "facility_id",
     "UPDATE core.po_line s SET facility_id = f.facility_id FROM core.facility f "
     "WHERE f.company_id = s.company_id AND f.channel_id = s.channel_id AND f.code = s.facility "
     "AND s.facility_id IS DISTINCT FROM f.facility_id {scope}"),
    ("po_line", "product_id",
     "UPDATE core.po_line s SET product_id = p.product_id FROM core.product p "
     "WHERE p.company_id = s.company_id AND p.sku_code = s.sku_code "
     "AND s.product_id IS DISTINCT FROM p.product_id {scope}"),
    ("stock_snapshot", "channel_id",
     "UPDATE core.stock_snapshot s SET channel_id = c.channel_id FROM core.channel c "
     "WHERE c.company_id = s.company_id AND c.channel_code = s.platform "
     "AND s.channel_id IS DISTINCT FROM c.channel_id {scope}"),
    ("stock_snapshot", "city_id",
     "UPDATE core.stock_snapshot s SET city_id = c.city_id FROM core.city c "
     "WHERE c.company_id = s.company_id AND c.city_code = lower(btrim(s.city)) "
     "AND s.city_id IS DISTINCT FROM c.city_id {scope}"),
    ("stock_snapshot", "facility_id",
     "UPDATE core.stock_snapshot s SET facility_id = f.facility_id FROM core.facility f "
     "WHERE f.company_id = s.company_id AND f.channel_id = s.channel_id AND f.code = s.facility "
     "AND s.facility_id IS DISTINCT FROM f.facility_id {scope}"),
    ("stock_snapshot", "product_id",
     "UPDATE core.stock_snapshot s SET product_id = p.product_id FROM core.product p "
     "WHERE p.company_id = s.company_id AND p.sku_code = s.sku_code "
     "AND s.product_id IS DISTINCT FROM p.product_id {scope}"),
    ("market_daily", "channel_id",
     "UPDATE core.market_daily s SET channel_id = c.channel_id FROM core.channel c "
     "WHERE c.company_id = s.company_id AND c.channel_code = s.platform "
     "AND s.channel_id IS DISTINCT FROM c.channel_id {scope}"),
    ("market_daily", "city_id",
     "UPDATE core.market_daily s SET city_id = c.city_id FROM core.city c "
     "WHERE c.company_id = s.company_id AND c.city_code = lower(btrim(s.city)) "
     "AND s.city_id IS DISTINCT FROM c.city_id {scope}"),
    ("market_daily", "product_id",
     "UPDATE core.market_daily s SET product_id = p.product_id FROM core.product p "
     "WHERE p.company_id = s.company_id AND p.sku_code = s.sku_code "
     "AND s.product_id IS DISTINCT FROM p.product_id {scope}"),
    ("market_daily", "dark_store_id",
     "UPDATE core.market_daily s SET dark_store_id = a.dark_store_id FROM core.dark_store_alias a "
     "WHERE a.company_id = s.company_id AND a.channel_id = s.channel_id AND a.raw_value = s.store_raw "
     "AND a.valid_to IS NULL AND s.dark_store_id IS DISTINCT FROM a.dark_store_id {scope}"),
]

# Which missing link means what, per the brief's five quarantine reasons.
QUARANTINE: list[tuple[str, str, str, str]] = [
    ("sellin_line", "unmatched_item", "product_id IS NULL AND sku_code IS NOT NULL",
     "sell-in row names a SKU with no product"),
    ("sellin_line", "unresolved_city", "city_id IS NULL AND btrim(coalesce(ship_city_raw, '')) <> ''",
     "ship city did not resolve to a planning city"),
    ("po_line", "no_listing", "product_id IS NULL AND platform_item_id IS NOT NULL",
     "PO names a platform item with no listing"),
    ("po_line", "unmapped_route", "facility_id IS NULL AND btrim(coalesce(facility, '')) <> ''",
     "PO names a facility with no DC"),
    ("stock_snapshot", "no_listing", "product_id IS NULL AND platform_item_id IS NOT NULL",
     "stock row names a platform item with no listing"),
    ("stock_snapshot", "unmapped_route", "facility_id IS NULL AND btrim(coalesce(facility, '')) <> ''",
     "stock row names a facility with no DC"),
    ("market_daily", "no_listing", "product_id IS NULL AND platform_item_id IS NOT NULL",
     "market row names a platform item with no listing"),
    # The store exists (auto-registered on first sighting) but nobody has said which city
    # it is in, so the row cannot be allocated. That is a queue item, not a dropped row.
    ("market_daily", "unresolved_store",
     "dark_store_id IS NOT NULL AND dark_store_id IN (SELECT dark_store_id FROM core.dark_store "
     "WHERE city_id IS NULL)", "dark store has no city yet"),
]

MODULE = {"sellin_line": "sellin", "po_line": "po", "stock_snapshot": "stock", "market_daily": "market"}


def _scope(import_id: str | None) -> tuple[str, dict[str, Any]]:
    params: dict[str, Any] = {"cid": None}
    if import_id is None:
        return "", params
    params["iid"] = import_id
    return "AND s.import_id = %(iid)s", params


def link(conn: psycopg.Connection[Any], company_id: str, import_id: str | None = None) -> dict[str, int]:
    """Fill in the surrogate keys. Idempotent: re-running changes nothing already correct."""
    scope, params = _scope(import_id)
    params["cid"] = company_id
    out: dict[str, int] = {}
    with conn.transaction():
        for table, column, sql in LINKS:
            stmt = sql.format(scope=scope) + " AND s.company_id = %(cid)s"
            out[f"{table}.{column}"] = conn.execute(stmt, params).rowcount
    return out


def quarantine(conn: psycopg.Connection[Any], company_id: str, import_id: str | None = None) -> dict[str, int]:
    """Park every fact row whose link is missing, classified by the step that failed.

    Re-running is safe: a row already parked for the same reason is not parked twice, and
    a row whose link now exists has its quarantine closed.
    """
    scope, params = _scope(import_id)
    params["cid"] = company_id
    out: dict[str, int] = {}
    with conn.transaction():
        for table, reason, cond, detail in QUARANTINE:
            n = conn.execute(f"""
                INSERT INTO raw.quarantine_row (company_id, import_id, module, row_num, payload, reason, detail)
                SELECT s.company_id, s.import_id, %(module)s, s.row_no, to_jsonb(s) - 'id', %(reason)s, %(detail)s
                FROM core.{table} s
                WHERE s.company_id = %(cid)s AND ({cond}) {scope}
                  AND NOT EXISTS (SELECT 1 FROM raw.quarantine_row q
                                  WHERE q.import_id = s.import_id AND q.row_num = s.row_no
                                    AND q.reason = %(reason)s AND q.resolved_at IS NULL)
            """, {**params, "module": MODULE[table], "reason": reason, "detail": detail}).rowcount
            if n:
                out[f"{table}:{reason}"] = n
            # A link that now exists closes the quarantine rather than leaving a stale queue item.
            conn.execute(f"""
                UPDATE raw.quarantine_row q SET resolved_at = now()
                WHERE q.company_id = %(cid)s AND q.reason = %(reason)s AND q.module = %(module)s
                  AND q.resolved_at IS NULL
                  AND NOT EXISTS (SELECT 1 FROM core.{table} s
                                  WHERE s.import_id = q.import_id AND s.row_no = q.row_num AND ({cond}))
            """, {**params, "module": MODULE[table], "reason": reason})
    return out


REGISTER_STORE_SQL = """
WITH seen AS (
  SELECT DISTINCT m.company_id, m.channel_id, btrim(m.store_raw) AS raw_name,
         min(m.market_date) AS first_seen, max(m.market_date) AS last_seen
  FROM core.market_daily m
  WHERE m.company_id = %(cid)s AND m.channel_id IS NOT NULL
    AND btrim(coalesce(m.store_raw, '')) <> '' {scope}
  GROUP BY 1, 2, 3
), made AS (
  INSERT INTO core.dark_store (company_id, channel_id, city_id, raw_name, first_seen, last_seen)
  SELECT s.company_id, s.channel_id, NULL, s.raw_name, s.first_seen, s.last_seen FROM seen s
  ON CONFLICT (company_id, channel_id, raw_name) DO UPDATE
    SET last_seen = greatest(core.dark_store.last_seen, excluded.last_seen),
        first_seen = least(core.dark_store.first_seen, excluded.first_seen)
  RETURNING dark_store_id, company_id, channel_id, raw_name
)
INSERT INTO core.dark_store_alias (company_id, raw_value, channel_id, dark_store_id)
SELECT m.company_id, m.raw_name, m.channel_id, m.dark_store_id FROM made m
WHERE NOT EXISTS (SELECT 1 FROM core.dark_store_alias a
                  WHERE a.company_id = m.company_id AND a.channel_id = m.channel_id
                    AND a.raw_value = m.raw_name AND a.valid_to IS NULL)
"""


def register_dark_stores(conn: psycopg.Connection[Any], company_id: str, import_id: str | None = None) -> int:
    """A market row naming an unknown store creates the store and an unresolved alias.

    The store is created with a null city on first sighting — the feed does not say which
    city it is in, and inventing one would be worse than leaving it for the review queue.
    The market row is never skipped. Returns the number of stores newly given an alias;
    needs channel_id set, so it runs between the two link passes.
    """
    scope, params = _scope(import_id)
    params["cid"] = company_id
    scope = scope.replace("s.import_id", "m.import_id")
    with conn.transaction():
        return conn.execute(REGISTER_STORE_SQL.format(scope=scope), params).rowcount


def run(conn: psycopg.Connection[Any], company_id: str, import_id: str | None = None) -> dict[str, Any]:
    """Link, register any store the market feed just named, link again, park the rest.

    Two link passes because a store is registered against its channel, and the channel is
    itself one of the links: the first pass gives the row its channel, registration then
    has something to hang the store on, and the second pass sets dark_store_id.
    """
    linked = link(conn, company_id, import_id)
    stores = register_dark_stores(conn, company_id, import_id)
    linked.update(link(conn, company_id, import_id))
    parked = quarantine(conn, company_id, import_id)
    log.info("resolve: %s stores registered, %s links set, %s rows quarantined",
             stores, sum(linked.values()), sum(parked.values()))
    return {"dark_stores_registered": stores, "links": linked, "quarantined": parked}
