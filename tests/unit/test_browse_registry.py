"""Phase 3: the one-table registry must stay honest without a database.

The screens are one component pointed at a registry entry, so the registry is where a
mistake would hide: a column that no longer exists, a filter the brief promises that a
relation cannot serve, a master with no archive path, or an identifier that reaches SQL
from the request instead of from here.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from api.routers.browse import FAMILIES, MODULE_ORDER, MODULES, QUEUES, Relation, column_name

ROOT = Path(__file__).resolve().parents[2]
MIGRATIONS = ROOT / "migrations"
SQL = "\n".join(f.read_text(encoding="utf-8") for f in sorted(MIGRATIONS.glob("[0-9][0-9][0-9][0-9]_*.sql"))
                if not f.name.endswith(".down.sql"))

# A selected column is one qualified reference, optionally cast and aliased. Nothing else.
SELECTED = re.compile(r"^[a-z_][a-z_0-9]*\.[a-z_]+(::\w+)?( -> '[a-z_]+')?( AS [a-z_]+)?$")


def _relations() -> list[tuple[str, str, Relation]]:
    return [(f, n, r) for f, rels in FAMILIES.items() for n, r in rels.items()]


@pytest.mark.parametrize(("family", "name", "rel"), _relations(), ids=lambda v: v if isinstance(v, str) else "")
def test_every_relation_names_only_real_columns(family: str, name: str, rel: Relation) -> None:
    """A column dropped by a later migration must break the registry, not a screen."""
    for col in rel.columns:
        assert SELECTED.match(col), f"{family}/{name}: {col} is not a plain column reference"
        bare = col.split(" AS ")[0].split(" -> ")[0].split("::")[0].split(".")[-1]
        assert re.search(rf"\b{re.escape(bare)}\b", SQL), f"{family}/{name}: no migration defines {bare}"


@pytest.mark.parametrize(("family", "name", "rel"), _relations(), ids=lambda v: v if isinstance(v, str) else "")
def test_no_relation_smuggles_an_expression_into_sql(family: str, name: str, rel: Relation) -> None:
    """Everything the handler interpolates comes from here, so here is where it is checked."""
    blob = " ".join((rel.sql, *rel.columns, rel.order_by))
    for bad in (";", "--", "/*"):
        assert bad not in blob, f"{family}/{name} contains {bad!r}"


# The modules built on a fact table: these carry a business date and the full filter set.
FACT_MODULES = ("sales", "supply", "inventory", "market")


def test_the_shared_filters_reach_every_fact_module() -> None:
    """The brief filters by channel, city, period and sku. All four, every fact module."""
    for name in FACT_MODULES:
        rel = MODULES[name]
        assert rel.channel_column, f"{name} cannot be filtered by channel"
        assert rel.city_column, f"{name} cannot be filtered by city"
        assert rel.date_column, f"{name} cannot be filtered by period"
        assert rel.sku_column, f"{name} cannot be filtered by sku"


def test_every_module_has_a_tab_and_every_tab_a_module() -> None:
    """MODULE_ORDER is what the screen renders; a name in one and not the other is a gap."""
    assert [n for n, _ in MODULE_ORDER] == ["sku", "sales", "channel", "geography",
                                            "inventory", "supply", "market"]
    assert sorted(MODULES) == sorted(n for n, _ in MODULE_ORDER)
    assert all(label for _, label in MODULE_ORDER), "a tab with no label"


def test_every_fact_row_links_to_its_import() -> None:
    for name in FACT_MODULES:
        assert any(column_name(c) == "import_id" for c in MODULES[name].columns), \
            f"{name} rows cannot link to their import event"


def test_editable_modules_archive_and_never_delete() -> None:
    for name, rel in MODULES.items():
        if not rel.editable:
            continue
        cols = {column_name(c) for c in rel.columns}
        assert rel.archive, f"{name} is editable but cannot be archived"
        assert "archived_at" in cols, f"{name} offers no archive state"


def test_the_four_queues_the_brief_names_all_exist() -> None:
    assert set(QUEUES) == {"unmatched_items", "unresolved_stores", "unresolved_cities", "unmapped_routes"}
    # Each resolves by writing a different kind of row; the component is what they share.
    assert len({q.writes for q in QUEUES.values()}) == 4


def test_no_browse_route_puts_a_filter_in_the_path() -> None:
    """Channel, city, period and principal are query parameters, never path segments."""
    source = (ROOT / "api/routers/browse.py").read_text(encoding="utf-8")
    for route in re.findall(r'@router\.\w+\("([^"]+)"\)', source):
        segments = {s.strip("{}") for s in route.split("/") if s.startswith("{")}
        assert not (segments & {"channel", "city", "period", "principal", "company"}), \
            f"{route} puts a filter in the path"
