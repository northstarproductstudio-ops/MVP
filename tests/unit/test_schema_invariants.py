"""Phase 1a/1b acceptance: invariants the schema itself must hold, read from the migration SQL.

These parse migrations/*.sql rather than querying a database, so they run in CI without
Postgres and fail the moment a new migration breaks an invariant.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
MIGRATIONS = ROOT / "migrations"

# Empty since phase 2: 0010 put a currency column on every table that holds money, so
# invariant 8 holds with no exceptions. The hook stays so that if a future migration has
# to carry one, it is written down here rather than quietly skipped.
LEGACY_MONEY_WITHOUT_CURRENCY: dict[str, set[str]] = {}

# The hard deletes the app layer exposes. Unresolved: does deleting a chat session become
# an archive? Pinned here so another one cannot appear unnoticed.
#
# core.session_import is a chat's choice of which imports to read, and setting a choice
# replaces it: the delete removes rows that say "this chat uses that file", never a file,
# an import or a row of data. 0014 cascades it from the chat for the same reason.
KNOWN_APP_DELETES = {
    "api/routers/sessions.py": {"DELETE FROM meta.job_queue", "DELETE FROM core.chat_session",
                                "DELETE FROM core.session_import"},
}

MONEY_NAME = re.compile(r"(?:^|_)(mrp|sp|price|cost|amount|revenue|fee)(?:$|_)")
# A ratio built from money is not money, and a column that names its unit already carries it.
NOT_MONEY = re.compile(r"share|pct|ratio|_usd$|_inr$")
CONSTRAINT_START = re.compile(r"^(check|unique|primary|foreign|constraint|exclude)\b", re.I)


# The shipped source. dist/ and out/ are gitignored build copies and go stale by design.
SOURCE_DIRS = ("api", "core", "worker", "scripts")


def _source_files() -> list[Path]:
    return sorted(f for d in SOURCE_DIRS for f in (ROOT / d).rglob("*.py"))


def _forward() -> list[Path]:
    """Numbered migrations in order, excluding the .down.sql companions."""
    return sorted(f for f in MIGRATIONS.glob("[0-9][0-9][0-9][0-9]_*.sql") if not f.name.endswith(".down.sql"))


def _split_top_level(body: str) -> list[str]:
    parts, depth, cur = [], 0, []
    for ch in body:
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
        if ch == "," and depth == 0:
            parts.append("".join(cur))
            cur = []
        else:
            cur.append(ch)
    if "".join(cur).strip():
        parts.append("".join(cur))
    return parts


def _tables() -> dict[str, dict[str, str]]:
    """{'core.product': {'sku_code': 'text not null', ...}} across every forward migration."""
    out: dict[str, dict[str, str]] = {}
    for f in _forward():
        sql = f.read_text(encoding="utf-8")
        for m in re.finditer(r"CREATE TABLE (?:IF NOT EXISTS )?(\w+\.\w+)\s*\(", sql):
            start = m.end()
            depth, i = 1, start
            while depth:
                if sql[i] == "(":
                    depth += 1
                elif sql[i] == ")":
                    depth -= 1
                i += 1
            cols: dict[str, str] = {}
            for part in _split_top_level(sql[start : i - 1]):
                line = part.strip()
                if not line or CONSTRAINT_START.match(line):
                    continue
                name, _, rest = line.partition(" ")
                cols[name.strip('"')] = rest.strip().lower()
            out[m.group(1)] = cols
        for m in re.finditer(r"ALTER TABLE (\w+\.\w+)\s*(.*?);", sql, re.S):
            # Split on top-level commas, so a CHECK (x IN ('a', 'b')) stays in one piece.
            for part in _split_top_level(m.group(2)):
                add = re.match(r"\s*ADD COLUMN (\w+)\s+(.+)", part, re.S)
                if add:
                    out.setdefault(m.group(1), {})[add.group(1)] = " ".join(add.group(2).split()).lower()
            for ren in re.finditer(r"RENAME COLUMN (\w+)\s+TO\s+(\w+)", m.group(2), re.I):
                cols = out.get(m.group(1), {})
                if ren.group(1) in cols:
                    cols[ren.group(2)] = cols.pop(ren.group(1))
        for m in re.finditer(r"DROP TABLE (?:IF EXISTS )?(\w+\.\w+)", sql):
            out.pop(m.group(1), None)
    return out


def _views() -> dict[str, str]:
    """{'core.sku_crosswalk': '<full CREATE VIEW text>'} across every forward migration."""
    out: dict[str, str] = {}
    for f in _forward():
        sql = f.read_text(encoding="utf-8")
        for m in re.finditer(r"CREATE (?:OR REPLACE )?VIEW (\w+\.\w+)(.*?);", sql, re.S):
            out[m.group(1)] = m.group(0)
        for m in re.finditer(r"DROP VIEW (?:IF EXISTS )?(\w+\.\w+)", sql):
            out.pop(m.group(1), None)
    return out


TABLES = _tables()
VIEWS = _views()

MASTERS = ["core.product", "core.channel", "core.city", "core.facility", "core.dark_store"]
LINKS = ["core.listing", "core.coverage", "core.assortment_exception", "core.dc_service_area",
         "core.supply_route", "core.city_alias", "core.dark_store_alias", "core.pack_config",
         "core.customer_rule"]


def test_the_migration_parsed_at_all() -> None:
    assert len(TABLES) > 30, f"parser found only {len(TABLES)} tables"
    for t in MASTERS + LINKS:
        assert t in TABLES, f"{t} missing from migrations"


@pytest.mark.parametrize("table", sorted(set(TABLES) - {"meta.schema_migration"}))
def test_every_table_carries_the_principal(table: str) -> None:
    """company_id is the principal id; invariant 8 reduces to this."""
    assert "company_id" in TABLES[table], f"{table} has no company_id"


@pytest.mark.parametrize("table", MASTERS)
def test_masters_archive_rather_than_delete(table: str) -> None:
    assert "archived_at" in TABLES[table] or "lifecycle" in TABLES[table], \
        f"{table} can only be removed by DELETE"


@pytest.mark.parametrize("table", sorted(TABLES))
def test_money_columns_have_a_currency_beside_them(table: str) -> None:
    cols = TABLES[table]
    money = {c for c, t in cols.items()
             if t.startswith("numeric") and MONEY_NAME.search(c) and not NOT_MONEY.search(c)}
    legacy = LEGACY_MONEY_WITHOUT_CURRENCY.get(table, set())
    assert money >= legacy, f"{table}: LEGACY list names columns that no longer exist: {legacy - money}"
    uncovered = money - legacy
    if uncovered:
        assert "currency" in cols, f"{table}: money columns {sorted(uncovered)} with no currency column"


@pytest.mark.parametrize("table", LINKS)
def test_links_are_effective_dated(table: str) -> None:
    cols = TABLES[table]
    assert "valid_from" in cols and "valid_to" in cols, f"{table} is not effective-dated"
    assert "not null" in cols["valid_from"], f"{table}.valid_from must be NOT NULL"
    assert "not null" not in cols["valid_to"], f"{table}.valid_to must be nullable (null = open)"


@pytest.mark.parametrize("table", LINKS)
def test_link_natural_keys_are_unique_over_open_windows(table: str) -> None:
    sql = "\n".join(f.read_text(encoding="utf-8") for f in _forward())
    name = table.split(".", 1)[1]
    pat = re.compile(rf"CREATE UNIQUE INDEX {name}_open ON {re.escape(table)}\s*\([^)]*\)\s*WHERE valid_to IS NULL", re.S)
    assert pat.search(sql), f"{table} has no partial unique index over open validity windows"


@pytest.mark.parametrize("name", ["0008_dimensions.sql", "0009_cutover.sql"])
def test_dimensional_tables_grant_no_delete_to_the_api_role(name: str) -> None:
    sql = (MIGRATIONS / name).read_text(encoding="utf-8")
    grants = re.findall(r"GRANT (.+?) ON .+? TO app_api", sql)
    assert grants, f"{name} grants nothing to app_api"
    for g in grants:
        assert "DELETE" not in g, f"{name} grants DELETE to app_api: {g}"


def test_app_layer_exposes_no_new_delete_path() -> None:
    found: dict[str, set[str]] = {}
    for path in sorted((ROOT / "api").rglob("*.py")):
        text = path.read_text(encoding="utf-8")
        hits = {m.group(0).strip() for m in re.finditer(r"DELETE FROM [\w.]+", text)}
        hits |= {"@router.delete" for _ in re.finditer(r"@router\.delete\(", text)}
        if hits:
            found[str(path.relative_to(ROOT))] = hits
    expected = {k: v | {"@router.delete"} for k, v in KNOWN_APP_DELETES.items()}
    assert found == expected, f"app-layer delete paths changed: {found} != {expected}"


# --------------------------------------------------------------------- phase 1b cutover

RETIRED = ["core.sku_crosswalk", "core.city_map", "core.customer_map"]
# Same names, now views, so every reader keeps working against one store.
REPLACED_BY_VIEW = ["core.sku_crosswalk", "core.city_map"]


@pytest.mark.parametrize("table", RETIRED)
def test_the_legacy_maps_are_no_longer_tables(table: str) -> None:
    assert table not in TABLES, f"{table} is still a table; the cutover left two sources of truth"


@pytest.mark.parametrize("name", REPLACED_BY_VIEW)
def test_the_legacy_maps_survive_as_views(name: str) -> None:
    assert name in VIEWS, f"{name} vanished instead of becoming a view; its readers break"
    assert "security_invoker = true" in VIEWS[name], \
        f"{name} must be security_invoker so the base tables' RLS applies to the caller"


def test_no_code_writes_to_a_view() -> None:
    """A view is read-only here: writers must target core.listing / core.city_alias."""
    bad = []
    for path in _source_files():
        text = path.read_text(encoding="utf-8")
        for name in REPLACED_BY_VIEW:
            if re.search(rf"(INSERT INTO|UPDATE|DELETE FROM)\s+{re.escape(name)}\b", text):
                bad.append(f"{path.relative_to(ROOT)} -> {name}")
    assert not bad, f"writes to a view: {bad}"


def test_customer_rule_uses_the_spelled_out_names() -> None:
    cols = TABLES["core.customer_rule"]
    assert "precedence" in cols and "match_type" in cols, f"customer_rule columns: {sorted(cols)}"
    assert "ord" not in cols and "match" not in cols, "the old shorthand columns are still there"


def test_no_code_still_reads_the_old_customer_rule_names() -> None:
    bad = []
    for path in _source_files():
        text = path.read_text(encoding="utf-8")
        if "core.customer_rule" not in text:
            continue
        if re.search(r"\b(ord|match)\b\s*(,|=|FROM)", text) and "precedence" not in text:
            bad.append(str(path.relative_to(ROOT)))
    assert not bad, f"still reading customer_rule.ord / .match: {bad}"


def test_listing_holds_the_review_queue() -> None:
    """An unresolved platform item is a pending listing, never a dropped row."""
    cols = TABLES["core.listing"]
    for c in ("match_method", "score", "candidates", "confirmed_by", "confirmed_at", "platform_name"):
        assert c in cols, f"core.listing has no {c}; the crosswalk review state has nowhere to live"
    sql = (MIGRATIONS / "0009_cutover.sql").read_text(encoding="utf-8")
    assert "ALTER COLUMN product_id DROP NOT NULL" in sql, \
        "listing.product_id must be nullable or an unmatched item cannot be recorded"
    assert "listing_matched" in sql, "nothing pins 'no product' to 'unmatched'"


def test_every_forward_migration_has_a_reverse() -> None:
    for f in _forward():
        assert (MIGRATIONS / f"{f.stem}.down.sql").exists() or int(f.name[:4]) < 8, \
            f"{f.name} cannot be reverted"


# ---------------------------------------------------------- phase 2 tiers and facts

FACTS = ["core.sellin_line", "core.po_line", "core.stock_snapshot", "core.market_daily", "core.extra_value"]
QTY_NAME = re.compile(r"(?:^|_)(qty|quantity|units|soh)(?:$|_)")
# Units per case is a pack ratio, not a measured quantity: it is already "units per case".
NOT_QTY = re.compile(r"per_case|case_size")
# Tiers run one way: Outputs -> Snapshot -> Resolved -> Raw + Masters (invariant 4).
TIER = {"raw": 0, "resolved": 1, "snapshot": 2, "output": 3}


@pytest.mark.parametrize("table", FACTS)
def test_every_fact_carries_its_import(table: str) -> None:
    """Invariant 6: provenance is not optional."""
    cols = TABLES[table]
    assert "import_id" in cols, f"{table} has no import_id"
    assert "not null" in cols["import_id"] or table == "core.sku_master", f"{table}.import_id is nullable"


@pytest.mark.parametrize("table", FACTS)
def test_every_fact_has_two_clocks(table: str) -> None:
    """Invariant 5: the date the row describes, and when the import that wrote it arrived."""
    cols = TABLES[table]
    assert "ingested_at" in cols, f"{table} has no arrival timestamp"
    assert "created_at" not in cols, f"{table} still has the ambiguous created_at"
    business = {c for c in cols if c.endswith("_date") or c == "market_date"}
    assert business or table == "core.extra_value", f"{table} has no business date"


@pytest.mark.parametrize("table", sorted(TABLES))
def test_quantity_columns_have_a_unit_of_measure(table: str) -> None:
    """Second half of invariant 8. One uom per table: a row's quantities count one thing."""
    cols = TABLES[table]
    qty = {c for c, t in cols.items()
           if QTY_NAME.search(c) and not NOT_QTY.search(c)
           and (t.startswith("integer") or t.startswith("numeric"))}
    if qty:
        assert any(c.endswith("uom") or c.endswith("unit") for c in cols), \
            f"{table}: quantity columns {sorted(qty)} with no unit of measure"


@pytest.mark.parametrize("table", ["core.sellin_line", "core.po_line", "core.stock_snapshot",
                                   "core.market_daily"])
def test_facts_key_on_surrogates_not_vendor_strings(table: str) -> None:
    """Invariant 3. The text columns stay for display; the ids are what links resolve to."""
    cols = TABLES[table]
    assert "product_id" in cols, f"{table} has no product_id"
    assert "channel_id" in cols, f"{table} has no channel_id"


def test_the_import_tier_is_split() -> None:
    assert "raw.dataset" not in TABLES and "raw.dataset" not in VIEWS, \
        "raw.dataset survived; the file and the act of importing it are still one row"
    for t in ("raw.inbox_file", "raw.import_event", "raw.quarantine_row"):
        assert t in TABLES, f"{t} missing"
    assert "content_sha256" in TABLES["raw.inbox_file"], "dedupe needs the content hash on the file"
    assert "original_filename" in TABLES["raw.inbox_file"]
    assert "mode" in TABLES["raw.import_event"] and "rows_rejected" in TABLES["raw.import_event"]


def test_quarantine_classifies_every_failure_the_brief_names() -> None:
    """Invariant 9: quarantined, not dropped, and classified so a queue can act."""
    reason = TABLES["raw.quarantine_row"]["reason"]
    for r in ("unmatched_item", "unresolved_store", "unresolved_city", "unmapped_route", "no_listing"):
        assert r in reason, f"quarantine reason {r} is not a permitted value"
    assert "resolved_at" in TABLES["raw.quarantine_row"], "a quarantined row cannot be cleared"


def test_every_template_in_the_library_has_a_raw_relation() -> None:
    """The brief asks for one raw relation per source template."""
    import yaml

    keys = {e["key"] for e in yaml.safe_load((ROOT / "config/seed/file_types.yaml").read_text(encoding="utf-8"))}
    missing = {k for k in keys if f"raw.{k}" not in VIEWS and f"raw.{k}" not in TABLES}
    assert not missing, f"templates with no raw relation: {sorted(missing)}"


# ---------------------------------------------------- phase 4 snapshot and exports


def test_the_run_record_says_whether_the_agent_was_on() -> None:
    """plan_run is meta.workflow_run reshaped, not a second table beside it."""
    assert "plan_run" not in TABLES, "a second run table was created instead of reshaping workflow_run"
    cols = TABLES["meta.workflow_run"]
    for c in ("workflow_version_id", "config_version_id", "as_of", "started_at", "status", "agent_enabled"):
        assert c in cols, f"meta.workflow_run has no {c}"


def test_the_frozen_slice_is_immutable_by_trigger() -> None:
    sql = (MIGRATIONS / "0012_exports.sql").read_text(encoding="utf-8")
    assert "BEFORE UPDATE OR DELETE ON meta.workspace_snapshot" in sql, \
        "nothing stops a snapshot being changed after a run read it"


def test_an_export_artifact_carries_what_the_brief_lists() -> None:
    cols = TABLES["core.export_artifact"]
    for c in ("run_id", "artifact_type", "contract_version", "generated_at", "checksum", "destination",
              "status", "consumer", "rejection_reason"):
        assert c in cols, f"core.export_artifact has no {c}"
    for state in ("generated", "delivered", "acknowledged", "rejected"):
        assert state in cols["status"], f"{state} is not a permitted export status"
    assert "not null" in cols["checksum"], "an artifact with no checksum cannot be compared"


def test_a_duplicate_export_cannot_start_a_second_job() -> None:
    sql = (MIGRATIONS / "0012_exports.sql").read_text(encoding="utf-8")
    assert re.search(r"CREATE UNIQUE INDEX export_artifact_in_flight .*WHERE status = 'generating'", sql, re.S), \
        "nothing stops two exports of the same artifact running at once"


def test_plan_lines_carry_their_grain_and_say_when_they_were_allocated() -> None:
    cols = TABLES["core.dp_output"]
    assert "grain" in cols and "city" in cols["grain"] and "dc" in cols["grain"]
    assert "allocation_rule_id" in cols and "allocated" in cols
    sql = (MIGRATIONS / "0012_exports.sql").read_text(encoding="utf-8")
    assert "dp_output_allocated" in sql, "an allocated line could be written without naming its rule"
