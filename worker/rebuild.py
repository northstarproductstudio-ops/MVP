"""Rebuild Resolved from Raw plus the current masters (invariant 10).

Resolved is derived, so it must be reproducible. This rebuilds every resolved fact table
for a company from raw.raw_record — the rows exactly as each file carried them — through
the mapping version that import saved and the masters as they stand now. It never reads
the fact tables it is about to write, and it never touches Storage: the raw rows are the
source, so a rebuild works even if the original upload is long gone.

Determinism: a fact row's primary key is derived from its import and row number
(core.ids.fact_id) and its ingested_at is the import's own start, not the clock. Two
rebuilds therefore produce identical tables, which is what the phase-2 acceptance asserts.
"""

from __future__ import annotations

from typing import Any

import pandas as pd
import psycopg
from psycopg.rows import dict_row

from core.domain.adapters.base import SourceSheet
from core.domain.importing import mapping_from_rows, materialize
from core.logging import get_logger
from core.plan_config import PlanConfig
from worker import masters, resolve

log = get_logger(__name__)

FACT_TABLES = ("sellin_line", "po_line", "stock_snapshot", "market_daily", "extra_value")


def source_sheets(conn: psycopg.Connection[Any], import_id: str) -> list[SourceSheet]:
    """Rebuild the adapter's input frames from raw.raw_record.

    The header row each sheet was read at is kept in the import's saved proposal, so the
    frames come back with the same index the original read produced.
    """
    ev = conn.execute("SELECT proposal FROM raw.import_event WHERE import_id=%s", (import_id,)).fetchone()
    headers = {s["sheet"]: s["header_row"] for s in ((ev["proposal"] or {}).get("sheets") or [])} if ev else {}
    rows = conn.execute("SELECT sheet, row_no, data FROM raw.raw_record WHERE import_id=%s "
                        "ORDER BY sheet, row_no", (import_id,)).fetchall()
    by_sheet: dict[str, list[tuple[int, dict[str, Any]]]] = {}
    for r in rows:
        by_sheet.setdefault(r["sheet"], []).append((r["row_no"], r["data"]))
    out = []
    for sheet, recs in by_sheet.items():
        frame = pd.DataFrame([d for _, d in recs], index=[n for n, _ in recs])
        out.append(SourceSheet(sheet, headers.get(sheet, 1), frame))
    return out


def rebuild_import(conn: psycopg.Connection[Any], company_id: str, import_id: str, cfg: PlanConfig) -> int:
    """Re-materialise one import's facts from its raw rows.

    Returns the rows written, or -1 when the import has no raw rows to rebuild from. The
    difference matters: zero rows written is a real result, no raw is a gap, and a caller
    comparing before and after must not read the second as agreement.
    """
    from worker.importer import write_materialized  # local: importer imports this module

    ev = conn.execute(
        """SELECT e.import_id::text AS id, e.template, e.mapping_version_id, e.started_at,
                  f.original_filename
           FROM raw.import_event e JOIN raw.inbox_file f ON f.inbox_file_id = e.inbox_file_id
           WHERE e.import_id=%s AND e.company_id=%s""", (import_id, company_id)).fetchone()
    if not ev or not ev["template"]:
        return -1
    sources = source_sheets(conn, import_id)
    if not sources and ev["template"] != "custom":
        return -1
    mrows = [dict(r) for r in conn.execute(
        "SELECT source_sheet, source_field, variable, state FROM core.field_mapping WHERE version_id=%s",
        (ev["mapping_version_id"],)).fetchall()] if ev["mapping_version_id"] else []
    res = materialize(sources, ev["template"], mapping_from_rows(mrows), {
        "import_id": import_id, "file_name": ev["original_filename"],
        "own_brand_names": _brands(conn, company_id, cfg)})
    return write_materialized(conn, company_id, import_id, res, ev["started_at"])


def _brands(conn: psycopg.Connection[Any], company_id: str, cfg: PlanConfig) -> list[str]:
    row = conn.execute("SELECT own_brand_names FROM core.company WHERE company_id=%s LIMIT 1",
                       (company_id,)).fetchone()
    return list(row["own_brand_names"]) if row and row["own_brand_names"] else list(cfg.get("brand.own_names"))


def rebuild_all(conn: psycopg.Connection[Any], company_id: str, cfg: PlanConfig) -> dict[str, Any]:
    """The single command: every resolved table, from raw plus the current masters.

    Imports are replayed oldest first so that a later import still wins on a natural key,
    exactly as it did the first time round.
    """
    conn.row_factory = dict_row
    ids = [r["id"] for r in conn.execute(
        "SELECT import_id::text AS id FROM raw.import_event WHERE company_id=%s AND status IN ('ready','mapped') "
        "ORDER BY started_at, import_id", (company_id,)).fetchall()]
    written, rebuilt, no_raw = 0, 0, []
    for iid in ids:
        n = rebuild_import(conn, company_id, iid, cfg)
        if n < 0:
            no_raw.append(iid)
        else:
            written += n
            rebuilt += 1
    m = masters.sync(conn, company_id)
    r = resolve.run(conn, company_id)
    log.info("rebuilt %s of %s imports, %s rows", rebuilt, len(ids), written)
    return {"imports": len(ids), "rebuilt": rebuilt, "no_raw": no_raw, "rows_written": written,
            "masters_added": m, "resolve": r}
