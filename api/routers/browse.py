"""Phase 3: one table endpoint over data, links and masters, plus the review queues.

Every screen in the brief is the same screen with a different relation behind it, so this
is one handler per family rather than one per table. What varies — the relation, the
columns, how ?channel= and friends map onto it — is data in BROWSE below, never a string
the caller supplies: the path segment is looked up in that registry, so no identifier
reaches SQL unchecked.

Nothing here computes a planning figure (invariant 1). Rows are selected, filtered and
paged; no value is rounded, scaled, converted or summed. The only numbers this module
produces are row counts.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
from pydantic import Field as PydField

from api.deps import CurrentUser, pool
from core.db import tenant_transaction

router = APIRouter(tags=["browse"])
PAGE = 100
MAX_PAGE = 500


@dataclass(frozen=True)
class Relation:
    """One browsable relation and how the shared filters reach it."""

    sql: str                                  # FROM ... [JOIN ...]; must expose company_id
    columns: tuple[str, ...]                  # exactly what is selected, in display order
    date_column: str | None = None            # what ?period=YYYY-MM filters
    channel_column: str | None = None
    city_column: str | None = None
    sku_column: str | None = None
    order_by: str = "1"
    archive: tuple[str, str] | None = None    # (table, primary key) for the archive action
    # What archiving sets besides archived_at. Each master has its own status vocabulary,
    # so there is no single "inactive" to write.
    archived_state: tuple[str, str] | None = None
    editable: tuple[str, ...] = ()            # columns a master screen may create or edit


_FACT_JOIN = """
  FROM core.{t} x
  LEFT JOIN core.channel ch ON ch.channel_id = x.channel_id
  LEFT JOIN core.city    ct ON ct.city_id    = x.city_id
  LEFT JOIN core.product pr ON pr.product_id = x.product_id
"""

DATA: dict[str, Relation] = {
    "sellin": Relation(
        sql=_FACT_JOIN.format(t="sellin_line"),
        columns=("x.id::text AS id", "x.import_id::text AS import_id", "x.order_date", "x.ingested_at", "ch.channel_code", "ct.name AS city",
                 "pr.sku_code", "x.item_name", "x.customer_name", "x.qty_ordered", "x.qty_invoiced", "x.qty_uom",
                 "x.item_price", "x.mrp", "x.currency", "x.is_internal"),
        date_column="x.order_date", channel_column="ch.channel_code", city_column="ct.city_code",
        sku_column="pr.sku_code", order_by="x.order_date DESC, x.id"),
    "po": Relation(
        sql=_FACT_JOIN.format(t="po_line") + " LEFT JOIN core.facility fa ON fa.facility_id = x.facility_id",
        columns=("x.id::text AS id", "x.import_id::text AS import_id", "x.po_date", "x.ingested_at", "ch.channel_code", "ct.name AS city",
                 "fa.name AS facility", "pr.sku_code", "x.po_number", "x.platform_item_id", "x.qty_ordered",
                 "x.qty_received", "x.qty_open", "x.qty_uom", "x.unit_cost", "x.currency", "x.status"),
        date_column="x.po_date", channel_column="ch.channel_code", city_column="ct.city_code",
        sku_column="pr.sku_code", order_by="x.po_date DESC, x.id"),
    "stock": Relation(
        sql=_FACT_JOIN.format(t="stock_snapshot") + " LEFT JOIN core.facility fa ON fa.facility_id = x.facility_id",
        columns=("x.id::text AS id", "x.import_id::text AS import_id", "x.snapshot_date", "x.ingested_at", "ch.channel_code", "ct.name AS city",
                 "fa.name AS facility", "pr.sku_code", "x.platform_item_id", "x.soh_units", "x.qty_uom",
                 "x.run_rate", "x.doh"),
        date_column="x.snapshot_date", channel_column="ch.channel_code", city_column="ct.city_code",
        sku_column="pr.sku_code", order_by="x.snapshot_date DESC, x.id"),
    "market": Relation(
        sql=_FACT_JOIN.format(t="market_daily") + " LEFT JOIN core.dark_store ds ON ds.dark_store_id = x.dark_store_id",
        columns=("x.id::text AS id", "x.import_id::text AS import_id", "x.market_date", "x.ingested_at", "ch.channel_code", "ct.name AS city",
                 "ds.raw_name AS dark_store", "pr.sku_code", "x.platform_item_id", "x.product_name", "x.brand",
                 "x.sp", "x.mrp", "x.currency", "x.presence", "x.stock_status", "x.osa_pct"),
        date_column="x.market_date", channel_column="ch.channel_code", city_column="ct.city_code",
        sku_column="pr.sku_code", order_by="x.market_date DESC, x.id"),
}

LINKS: dict[str, Relation] = {
    "listing": Relation(
        sql="""FROM core.listing x
               JOIN core.channel ch ON ch.channel_id = x.channel_id
               LEFT JOIN core.product pr ON pr.product_id = x.product_id""",
        columns=("x.listing_id::text AS id", "ch.channel_code", "pr.sku_code", "x.platform_item_id", "x.platform_name",
                 "x.status", "x.match_method", "x.score", "x.channel_mrp", "x.currency",
                 "x.units_per_case_override", "x.valid_from", "x.valid_to"),
        channel_column="ch.channel_code", sku_column="pr.sku_code",
        order_by="ch.channel_code, x.platform_item_id", archive=("listing", "listing_id")),
    "coverage": Relation(
        sql="""FROM core.coverage x JOIN core.channel ch ON ch.channel_id = x.channel_id
               JOIN core.city ct ON ct.city_id = x.city_id""",
        columns=("x.coverage_id::text AS id", "ch.channel_code", "ct.name AS city", "x.po_cadence", "x.lead_time_days",
                 "x.live_from", "x.valid_from", "x.valid_to"),
        channel_column="ch.channel_code", city_column="ct.city_code",
        order_by="ch.channel_code, ct.name", archive=("coverage", "coverage_id")),
    "assortment_exception": Relation(
        sql="""FROM core.assortment_exception x JOIN core.channel ch ON ch.channel_id = x.channel_id
               JOIN core.city ct ON ct.city_id = x.city_id JOIN core.product pr ON pr.product_id = x.product_id""",
        columns=("x.assortment_exception_id::text AS id", "pr.sku_code", "ch.channel_code", "ct.name AS city",
                 "x.reason", "x.valid_from", "x.valid_to"),
        channel_column="ch.channel_code", city_column="ct.city_code", sku_column="pr.sku_code",
        order_by="pr.sku_code", archive=("assortment_exception", "assortment_exception_id")),
    "dc_service_area": Relation(
        sql="""FROM core.dc_service_area x JOIN core.facility fa ON fa.facility_id = x.facility_id
               JOIN core.city ct ON ct.city_id = x.city_id""",
        columns=("x.dc_service_area_id::text AS id", "fa.name AS facility", "ct.name AS city",
                 "x.valid_from", "x.valid_to"),
        city_column="ct.city_code", order_by="fa.name, ct.name",
        archive=("dc_service_area", "dc_service_area_id")),
    "supply_route": Relation(
        sql="""FROM core.supply_route x JOIN core.facility f1 ON f1.facility_id = x.from_facility_id
               JOIN core.facility f2 ON f2.facility_id = x.to_facility_id""",
        columns=("x.supply_route_id::text AS id", "f1.name AS from_facility", "f2.name AS to_facility",
                 "x.lead_time_days", "x.moq_cases", "x.transport_mode", "x.valid_from", "x.valid_to"),
        order_by="f1.name, f2.name", archive=("supply_route", "supply_route_id")),
    "customer_rule": Relation(
        sql="""FROM core.customer_rule x LEFT JOIN core.channel ch ON ch.channel_id = x.channel_id
               LEFT JOIN core.city ct ON ct.city_id = x.city_id""",
        columns=("x.id::text AS id", "x.precedence", "x.match_type", "x.pattern", "ch.channel_code", "ct.name AS city",
                 "x.valid_from", "x.valid_to"),
        channel_column="ch.channel_code", city_column="ct.city_code",
        order_by="x.precedence", archive=("customer_rule", "id")),
    "city_alias": Relation(
        sql="FROM core.city_alias x JOIN core.city ct ON ct.city_id = x.city_id",
        columns=("x.city_alias_id::text AS id", "x.raw_value", "ct.name AS city", "x.source",
                 "x.valid_from", "x.valid_to"),
        city_column="ct.city_code", order_by="x.raw_value", archive=("city_alias", "city_alias_id")),
    "dark_store_alias": Relation(
        sql="""FROM core.dark_store_alias x JOIN core.channel ch ON ch.channel_id = x.channel_id
               LEFT JOIN core.dark_store ds ON ds.dark_store_id = x.dark_store_id""",
        columns=("x.dark_store_alias_id::text AS id", "x.raw_value", "ch.channel_code", "ds.raw_name AS dark_store",
                 "x.valid_from", "x.valid_to"),
        channel_column="ch.channel_code", order_by="x.raw_value",
        archive=("dark_store_alias", "dark_store_alias_id")),
    "pack_config": Relation(
        sql="""FROM core.pack_config x JOIN core.product pr ON pr.product_id = x.product_id
               JOIN core.channel ch ON ch.channel_id = x.channel_id""",
        columns=("x.pack_config_id::text AS id", "pr.sku_code", "ch.channel_code", "x.units_per_case",
                 "x.rounding_rule", "x.valid_from", "x.valid_to"),
        channel_column="ch.channel_code", sku_column="pr.sku_code",
        order_by="pr.sku_code", archive=("pack_config", "pack_config_id")),
}

MASTERS: dict[str, Relation] = {
    "product": Relation(
        sql="FROM core.product x",
        columns=("x.product_id::text AS id", "x.sku_code", "x.name", "x.brand", "x.category", "x.pack_description",
                 "x.default_units_per_case", "x.shelf_life_days", "x.status", "x.archived_at"),
        sku_column="x.sku_code", order_by="x.sku_code", archive=("product", "product_id"),
        archived_state=("status", "discontinued"), editable=("sku_code", "name", "brand", "category", "pack_description", "default_units_per_case",
                  "shelf_life_days", "status")),
    "channel": Relation(
        sql="FROM core.channel x",
        columns=("x.channel_id::text AS id", "x.channel_code", "x.name", "x.po_model", "x.settlement_terms",
                 "x.case_rounding_rule", "x.status", "x.archived_at"),
        channel_column="x.channel_code", order_by="x.channel_code", archive=("channel", "channel_id"),
        archived_state=("status", "closed"), editable=("channel_code", "name", "po_model", "settlement_terms", "case_rounding_rule", "status")),
    "city": Relation(
        sql="FROM core.city x",
        columns=("x.city_id::text AS id", "x.city_code", "x.name", "x.tier", "x.status", "x.archived_at"),
        city_column="x.city_code", order_by="x.name", archive=("city", "city_id"),
        archived_state=("status", "inactive"), editable=("city_code", "name", "tier", "status")),
    "facility": Relation(
        sql="""FROM core.facility x LEFT JOIN core.channel ch ON ch.channel_id = x.channel_id
               LEFT JOIN core.city ct ON ct.city_id = x.city_id""",
        columns=("x.facility_id::text AS id", "x.name", "x.code", "x.kind", "x.owner", "ch.channel_code",
                 "ct.name AS city", "x.status", "x.archived_at"),
        channel_column="ch.channel_code", city_column="ct.city_code", order_by="x.name",
        archive=("facility", "facility_id"), archived_state=("status", "inactive"),
        editable=("name", "code", "kind", "owner", "status")),
    "dark_store": Relation(
        sql="""FROM core.dark_store x JOIN core.channel ch ON ch.channel_id = x.channel_id
               LEFT JOIN core.city ct ON ct.city_id = x.city_id""",
        columns=("x.dark_store_id::text AS id", "x.raw_name", "ch.channel_code", "ct.name AS city", "x.lifecycle",
                 "x.first_seen", "x.last_seen"),
        channel_column="ch.channel_code", city_column="ct.city_code", order_by="x.raw_name",
        # A dark store has no archived_at: its lifecycle column is where it retires to.
        archive=("dark_store", "dark_store_id"), archived_state=("lifecycle", "closed"),
        editable=("lifecycle",)),
}

FAMILIES: dict[str, dict[str, Relation]] = {"data": DATA, "links": LINKS, "masters": MASTERS}


async def _count(cur: Any, sql: str, args: dict[str, Any] | None = None) -> int:
    """A count(*) always returns a row; this says so once instead of at every call site."""
    await cur.execute(sql, args or {})
    row = await cur.fetchone()
    return int(row["n"]) if row else 0


def column_name(col: str) -> str:
    """The display name of a selected column: its alias, else the bare column name."""
    return col.split(" AS ")[-1].split("::")[0].split(" -> ")[0].split(".")[-1].strip()


def _relation(family: str, name: str) -> Relation:
    rels = FAMILIES.get(family)
    if rels is None or name not in rels:
        raise HTTPException(404, f"unknown {family}: {name}")
    return rels[name]


def _where(rel: Relation, channel: str | None, city: str | None, period: str | None,
           sku: str | None, q: str | None) -> tuple[str, dict[str, Any]]:
    """Build the filter. Every value is bound; only registry-declared columns are named."""
    parts, args = ["x.company_id = meta.current_company()"], {}
    for value, column, key in ((channel, rel.channel_column, "channel"), (city, rel.city_column, "city"),
                               (sku, rel.sku_column, "sku")):
        if value:
            if not column:
                raise HTTPException(400, f"this view cannot be filtered by {key}")
            parts.append(f"lower({column}) = lower(%({key})s)")
            args[key] = value
    if period:
        if not rel.date_column:
            raise HTTPException(400, "this view has no date to filter by")
        if len(period) != 7 or period[4] != "-":
            raise HTTPException(400, "period must be YYYY-MM")
        parts.append(f"to_char({rel.date_column}, 'YYYY-MM') = %(period)s")
        args["period"] = period
    if q:
        text = " || ' ' || ".join(f"coalesce(({c.split(' AS ')[0]})::text, '')" for c in rel.columns)
        parts.append(f"({text}) ILIKE %(q)s")
        args["q"] = f"%{q}%"
    return " AND ".join(parts), args


@router.get("/browse/{family}/{name}")
async def browse(family: str, name: str, user: CurrentUser, channel: str | None = None, city: str | None = None,
                 period: str | None = None, sku: str | None = None, q: str | None = None,
                 include_archived: bool = False, limit: int = PAGE, offset: int = 0) -> dict[str, Any]:
    """One table, filtered. Same shape for data, links and masters so one component reads it."""
    rel = _relation(family, name)
    where, args = _where(rel, channel, city, period, sku, q)
    if not include_archived:
        if family == "masters":
            where += " AND x.lifecycle <> 'closed'" if name == "dark_store" else " AND x.archived_at IS NULL"
        elif family == "links":
            where += " AND x.valid_to IS NULL"
    cols = ", ".join(rel.columns)
    async with tenant_transaction(pool(), user.company_id) as cur:
        total = await _count(cur, f"SELECT count(*) AS n {rel.sql} WHERE {where}", args)  # noqa: S608
        await cur.execute(f"SELECT {cols} {rel.sql} WHERE {where} ORDER BY {rel.order_by} "  # noqa: S608
                          f"LIMIT %(limit)s OFFSET %(offset)s",
                          {**args, "limit": min(limit, MAX_PAGE), "offset": offset})
        rows = [dict(r) for r in await cur.fetchall()]
    return {"family": family, "name": name, "total": total, "limit": min(limit, MAX_PAGE), "offset": offset,
            "columns": [column_name(c) for c in rel.columns],
            "editable": list(rel.editable), "archivable": rel.archive is not None, "rows": rows}


@router.get("/browse")
async def families(user: CurrentUser) -> dict[str, Any]:
    """What the one table component can be pointed at."""
    return {f: sorted(rels) for f, rels in FAMILIES.items()}


@router.post("/browse/{family}/{name}/{row_id}/archive")
async def archive(family: str, name: str, row_id: str, user: CurrentUser) -> dict[str, Any]:
    """Archive, never delete (invariant 2).

    A master gets archived_at; a link gets its validity window closed today. Either way
    the row stays and its history stays readable.
    """
    rel = _relation(family, name)
    if not rel.archive:
        raise HTTPException(400, f"{name} cannot be archived")
    table, pk = rel.archive
    if family == "masters":
        # dark_store has no archived_at; its retirement is the lifecycle column alone.
        sets = ["archived_at = now()"] if name != "dark_store" else []
        if rel.archived_state:
            sets.append(f"{rel.archived_state[0]} = %(state)s")
        clause, args = ", ".join(sets), {"state": rel.archived_state[1] if rel.archived_state else None}
    else:
        clause, args = "valid_to = CURRENT_DATE", {}
    async with tenant_transaction(pool(), user.company_id) as cur:
        await cur.execute(f"UPDATE core.{table} SET {clause} WHERE {pk} = %(row_id)s "  # noqa: S608
                          f"RETURNING {pk}::text AS id", {**args, "row_id": row_id})
        row = await cur.fetchone()
    if not row:
        raise HTTPException(404, "row not found")
    return {"archived": row["id"]}


class MasterRow(BaseModel):
    values: dict[str, Any] = PydField(default_factory=dict)


@router.post("/browse/masters/{name}")
async def create_master(name: str, body: MasterRow, user: CurrentUser) -> dict[str, Any]:
    rel = _relation("masters", name)
    if not rel.editable:
        raise HTTPException(400, f"{name} is not editable here")
    cols = [c for c in body.values if c in rel.editable]
    if not cols:
        raise HTTPException(400, f"nothing to set; editable columns are {sorted(rel.editable)}")
    table, pk = rel.archive or (name, f"{name}_id")
    placeholders = ", ".join(f"%({c})s" for c in cols)
    async with tenant_transaction(pool(), user.company_id) as cur:
        await cur.execute(
            f"INSERT INTO core.{table} (company_id, {', '.join(cols)}) "  # noqa: S608
            f"VALUES (meta.current_company(), {placeholders}) RETURNING {pk}::text AS id",
            {c: body.values[c] for c in cols})
        row = await cur.fetchone()
    if not row:
        raise HTTPException(500, "the row was not created")
    return {"created": row["id"]}


@router.patch("/browse/masters/{name}/{row_id}")
async def edit_master(name: str, row_id: str, body: MasterRow, user: CurrentUser) -> dict[str, Any]:
    rel = _relation("masters", name)
    cols = [c for c in body.values if c in rel.editable]
    if not cols:
        raise HTTPException(400, f"nothing to set; editable columns are {sorted(rel.editable)}")
    table, pk = rel.archive or (name, f"{name}_id")
    sets = ", ".join(f"{c} = %({c})s" for c in cols)
    async with tenant_transaction(pool(), user.company_id) as cur:
        await cur.execute(f"UPDATE core.{table} SET {sets} WHERE {pk} = %(row_id)s "  # noqa: S608
                          f"RETURNING {pk}::text AS id", {**{c: body.values[c] for c in cols}, "row_id": row_id})
        row = await cur.fetchone()
    if not row:
        raise HTTPException(404, "row not found")
    return {"updated": row["id"]}


# ------------------------------------------------------------------------- review
# Four queues, one component. Each lists rows that cannot be planned until someone says
# what they are; each resolve action writes a different row, and none of them deletes.

@dataclass(frozen=True)
class Queue:
    title: str
    sql: str
    columns: tuple[str, ...]
    writes: str          # what resolving one creates, for the screen to say out loud
    order_by: str = "1"


QUEUES: dict[str, Queue] = {
    "unmatched_items": Queue(
        title="Unmatched items",
        sql="""FROM core.listing x JOIN core.channel ch ON ch.channel_id = x.channel_id
               WHERE x.company_id = meta.current_company() AND x.valid_to IS NULL
                 AND x.match_method IN ('review', 'unmatched')""",
        columns=("x.listing_id::text AS id", "ch.channel_code", "x.platform_item_id", "x.platform_name",
                 "x.match_method", "x.score", "x.candidates"),
        writes="listing", order_by="ch.channel_code, x.platform_item_id"),
    "unresolved_stores": Queue(
        title="Unresolved stores",
        sql="""FROM core.dark_store x JOIN core.channel ch ON ch.channel_id = x.channel_id
               WHERE x.company_id = meta.current_company() AND x.city_id IS NULL
                 AND x.lifecycle <> 'closed'""",
        columns=("x.dark_store_id::text AS id", "ch.channel_code", "x.raw_name", "x.first_seen", "x.last_seen"),
        writes="dark_store_alias", order_by="x.last_seen DESC NULLS LAST, x.raw_name"),
    "unresolved_cities": Queue(
        title="Unresolved cities",
        sql="""FROM raw.quarantine_row x
               WHERE x.company_id = meta.current_company() AND x.resolved_at IS NULL
                 AND x.reason = 'unresolved_city'""",
        columns=("x.quarantine_row_id::text AS id", "x.import_id::text AS import_id", "x.module", "x.row_num",
                 "x.payload -> 'ship_city_raw' AS raw_value", "x.detail", "x.ingested_at"),
        writes="city_alias", order_by="x.ingested_at DESC"),
    "unmapped_routes": Queue(
        title="Unmapped routes",
        sql="""FROM raw.quarantine_row x
               WHERE x.company_id = meta.current_company() AND x.resolved_at IS NULL
                 AND x.reason = 'unmapped_route'""",
        columns=("x.quarantine_row_id::text AS id", "x.import_id::text AS import_id", "x.module", "x.row_num",
                 "x.payload -> 'facility' AS raw_value", "x.detail", "x.ingested_at"),
        writes="supply_route", order_by="x.ingested_at DESC"),
}


@router.get("/review")
async def review_counts(user: CurrentUser) -> dict[str, Any]:
    out = []
    async with tenant_transaction(pool(), user.company_id) as cur:
        for key, qu in QUEUES.items():
            count = await _count(cur, f"SELECT count(*) AS n {qu.sql}")  # noqa: S608
            out.append({"queue": key, "title": qu.title, "writes": qu.writes, "count": count})
    return {"queues": out}


@router.get("/review/{queue}")
async def review_queue(queue: str, user: CurrentUser, q: str | None = None,
                       limit: int = PAGE, offset: int = 0) -> dict[str, Any]:
    qu = QUEUES.get(queue)
    if not qu:
        raise HTTPException(404, f"unknown queue: {queue}")
    where, args = "", {}
    if q:
        text = " || ' ' || ".join(f"coalesce(({c.split(' AS ')[0]})::text, '')" for c in qu.columns)
        where, args = f" AND ({text}) ILIKE %(q)s", {"q": f"%{q}%"}
    cols = ", ".join(qu.columns)
    async with tenant_transaction(pool(), user.company_id) as cur:
        total = await _count(cur, f"SELECT count(*) AS n {qu.sql}{where}", args)  # noqa: S608
        await cur.execute(f"SELECT {cols} {qu.sql}{where} ORDER BY {qu.order_by} "  # noqa: S608
                          f"LIMIT %(limit)s OFFSET %(offset)s",
                          {**args, "limit": min(limit, MAX_PAGE), "offset": offset})
        rows = [dict(r) for r in await cur.fetchall()]
    return {"queue": queue, "title": qu.title, "writes": qu.writes, "total": total,
            "columns": [column_name(c) for c in qu.columns], "rows": rows}


class Resolution(BaseModel):
    id: str                       # the queue row
    value: str | None = None      # the city, the store's city, or the destination facility
    extra: dict[str, Any] = PydField(default_factory=dict)


@router.post("/review/{queue}/resolve")
async def review_resolve(queue: str, body: list[Resolution], user: CurrentUser) -> dict[str, Any]:
    """Resolve rows in a queue. Each queue writes its own kind of row; none deletes."""
    if queue not in QUEUES:
        raise HTTPException(404, f"unknown queue: {queue}")
    done = 0
    async with tenant_transaction(pool(), user.company_id) as cur:
        for item in body:
            if queue == "unresolved_stores":
                await cur.execute(
                    """UPDATE core.dark_store SET city_id = (SELECT city_id FROM core.city
                         WHERE company_id = meta.current_company() AND city_code = lower(btrim(%s)))
                       WHERE dark_store_id = %s AND company_id = meta.current_company()""",
                    (item.value, item.id))
            elif queue == "unresolved_cities":
                await cur.execute(
                    """INSERT INTO core.city_alias (company_id, raw_value, city_id, source)
                       SELECT meta.current_company(), %s, c.city_id, 'user' FROM core.city c
                       WHERE c.company_id = meta.current_company() AND c.city_code = lower(btrim(%s))
                       ON CONFLICT DO NOTHING""", (item.extra.get("raw_value"), item.value))
                await cur.execute("UPDATE raw.quarantine_row SET resolved_at = now(), resolved_by = %s "
                                  "WHERE quarantine_row_id = %s", (user.user_id, item.id))
            elif queue == "unmapped_routes":
                await cur.execute(
                    """INSERT INTO core.supply_route (company_id, from_facility_id, to_facility_id, transport_mode)
                       SELECT meta.current_company(), %s::uuid, %s::uuid, 'road'
                       WHERE %s::uuid <> %s::uuid ON CONFLICT DO NOTHING""",
                    (item.extra.get("from_facility_id"), item.value,
                     item.extra.get("from_facility_id"), item.value))
                await cur.execute("UPDATE raw.quarantine_row SET resolved_at = now(), resolved_by = %s "
                                  "WHERE quarantine_row_id = %s", (user.user_id, item.id))
            else:  # unmatched_items: name the product this listing sells
                await cur.execute(
                    """UPDATE core.listing l SET product_id = p.product_id, match_method = 'manual',
                         status = 'active', score = 1, confirmed_by = %s, confirmed_at = now()
                       FROM core.product p
                       WHERE p.company_id = meta.current_company() AND p.sku_code = %s
                         AND l.listing_id = %s AND l.company_id = meta.current_company()""",
                    (user.user_id, item.value, item.id))
            done += cur.rowcount if cur.rowcount > 0 else 0
    return {"resolved": len(body), "rows_written": done}


@router.get("/readiness")
async def readiness(user: CurrentUser) -> dict[str, Any]:
    """What each channel's feeds carry, and what is lost where they do not.

    Per channel per field, from core.feed_capability — not per module. The statement names
    the channel, the missing field and the signal that goes with it.
    """
    lost = {"carries_price": "price and discount tracking",
            "carries_presence": "availability and share of shelf",
            "carries_stock_status": "out-of-stock correction",
            "carries_store_grain": "store-level allocation"}
    async with tenant_transaction(pool(), user.company_id) as cur:
        await cur.execute("""SELECT ch.channel_code, ch.name, f.feed_type, f.carries_price, f.carries_presence,
                                    f.carries_stock_status, f.carries_store_grain
                             FROM core.feed_capability f JOIN core.channel ch ON ch.channel_id = f.channel_id
                             WHERE f.company_id = meta.current_company()
                             ORDER BY ch.channel_code, f.feed_type""")
        rows = [dict(r) for r in await cur.fetchall()]
    by_channel: dict[str, dict[str, Any]] = {}
    for r in rows:
        c = by_channel.setdefault(r["channel_code"], {"channel": r["channel_code"], "name": r["name"],
                                                      "feeds": [], "gaps": []})
        c["feeds"].append(r["feed_type"])
        for field_name, signal in lost.items():
            if not r[field_name] and not any(g["field"] == field_name for g in c["gaps"]):
                c["gaps"].append({"field": field_name, "feed": r["feed_type"], "signal_lost": signal,
                                  "statement": f"{r['channel_code']} does not send "
                                               f"{field_name.removeprefix('carries_').replace('_', ' ')}; "
                                               f"{signal} is unavailable for this channel."})
    return {"channels": list(by_channel.values())}
