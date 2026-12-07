"""Postgres integration: migrations, RLS isolation, queue claims, chat lock, sweeper.

Needs DATABASE_URL_TEST (superuser on an empty database) — CI provides a Postgres service.
Skipped otherwise."""

from __future__ import annotations

import os
import subprocess
import sys
import uuid
from pathlib import Path

import psycopg
import pytest
from fastapi import HTTPException
from psycopg.rows import dict_row

URL = os.environ.get("DATABASE_URL_TEST")
pytestmark = pytest.mark.skipif(not URL, reason="DATABASE_URL_TEST not set")
ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture(scope="module")
def db() -> str:
    env = {**os.environ, "DATABASE_URL_SESSION": URL, "APP_API_PASSWORD": "test-app-api"}
    subprocess.run([sys.executable, "scripts/migrate.py"], cwd=ROOT, env=env, check=True)
    subprocess.run([sys.executable, "scripts/seed.py", "global"], cwd=ROOT, env=env, check=True)
    return URL  # type: ignore[return-value]


def _company(conn: psycopg.Connection) -> tuple[str, str]:
    cid = str(uuid.uuid4())
    conn.execute("INSERT INTO core.company (id, company_id, name) VALUES (%s,%s,'t')", (cid, cid))
    sid = conn.execute("INSERT INTO core.chat_session (company_id, title) VALUES (%s,'c') RETURNING id",
                       (cid,)).fetchone()[0]
    fid = conn.execute("INSERT INTO raw.inbox_file (company_id, content_sha256, original_filename, storage_key) "
                       "VALUES (%s,%s,'f','k') RETURNING inbox_file_id", (cid, uuid.uuid4().hex)).fetchone()[0]
    ds = conn.execute("INSERT INTO raw.import_event (company_id, inbox_file_id, session_id, status) "
                      "VALUES (%s,%s,%s,'ready') RETURNING import_id", (cid, fid, sid)).fetchone()[0]
    conn.execute("INSERT INTO core.sellin_line (company_id, import_id, row_no, order_date, sku_code, line_key) "
                 "VALUES (%s,%s,1,'2026-09-01','SKU1','k')", (cid, ds))
    run = conn.execute("INSERT INTO meta.workflow_run (company_id, session_id, target_month, \"trigger\") "
                       "VALUES (%s,%s,'2026-11-01','chat') RETURNING id", (cid, sid)).fetchone()[0]
    conn.execute("INSERT INTO meta.job_queue (company_id, run_id, session_id, kind) VALUES (%s,%s,%s,'plan')",
                 (cid, run, sid))
    return cid, str(sid)


def test_rls_isolates_every_table(db):
    with psycopg.connect(db, autocommit=True) as su:
        a, _ = _company(su)
        b, _ = _company(su)
        tables = [f"{r[0]}.{r[1]}" for r in su.execute(
            "SELECT schemaname, tablename FROM pg_tables WHERE schemaname IN ('raw','core','meta') "
            "AND tablename <> 'schema_migration'")]
    api_url = psycopg.conninfo.make_conninfo(db, user="app_api", password="test-app-api")
    with psycopg.connect(api_url) as conn:
        with conn.transaction():
            conn.execute("SELECT set_config('app.company_id', %s, true)", (a,))
            for t in tables:
                n = conn.execute(f"SELECT count(*) FROM {t} WHERE company_id = %s", (b,)).fetchone()[0]  # noqa: S608
                assert n == 0, t
            assert conn.execute("SELECT count(*) FROM core.sellin_line").fetchone()[0] >= 1
        with conn.transaction():  # no tenant set → nothing visible
            assert conn.execute("SELECT count(*) FROM core.sellin_line").fetchone()[0] == 0
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            with conn.transaction():
                conn.execute("SELECT set_config('app.company_id', %s, true)", (a,))
                conn.execute("INSERT INTO core.chat_session (company_id) VALUES (%s)", (b,))


def test_two_workers_never_claim_the_same_job(db):
    from worker import queue

    with psycopg.connect(db, autocommit=True) as su:
        su.execute("UPDATE meta.job_queue SET status='done' WHERE status IN ('queued','running')")
        _company(su)
        _company(su)
    with psycopg.connect(db, row_factory=dict_row) as c1, psycopg.connect(db, row_factory=dict_row) as c2:
        j1 = queue.claim(c1, "w1")
        j2 = queue.claim(c2, "w2")
        assert j1 and j2 and j1.id != j2.id
        assert queue.take_chat_lock(c1, j1.session_id)
        assert not queue.take_chat_lock(c2, j1.session_id)  # same chat: second worker backs off
        queue.release_chat_lock(c1, j1.session_id)


def test_claim_skips_chats_with_a_running_job(db):
    from worker import queue

    with psycopg.connect(db, autocommit=True) as su:
        su.execute("UPDATE meta.job_queue SET status='done' WHERE status IN ('queued','running')")
        cid, sid = _company(su)
        su.execute("INSERT INTO meta.job_queue (company_id, session_id, kind, status) VALUES (%s,%s,'import','running')",
                   (cid, sid))
    with psycopg.connect(db, row_factory=dict_row) as c:
        assert queue.claim(c, "w") is None


def test_sweeper_requeues_then_fails(db):
    from worker import queue

    with psycopg.connect(db, autocommit=True) as plain:
        plain.execute("UPDATE meta.job_queue SET status='done' WHERE status IN ('queued','running')")
        cid, sid = _company(plain)
    with psycopg.connect(db, autocommit=True, row_factory=dict_row) as su:
        su.execute("UPDATE meta.job_queue SET status='running', heartbeat_at=now() - interval '5 minutes', attempt=1 "
                   "WHERE session_id=%s", (sid,))
        assert queue.sweep(su) == {"requeued": 1, "failed": 0}
        su.execute("UPDATE meta.job_queue SET status='running', heartbeat_at=now() - interval '5 minutes', attempt=3 "
                   "WHERE session_id=%s", (sid,))
        assert queue.sweep(su) == {"requeued": 0, "failed": 1}
        st = su.execute("SELECT r.status FROM meta.workflow_run r JOIN meta.job_queue q ON q.run_id = r.id "
                        "WHERE q.session_id=%s", (sid,)).fetchone()["status"]
        assert st == "failed"


def test_delete_chat_cascades_and_waits_for_running_jobs(db, monkeypatch):
    import asyncio
    from types import SimpleNamespace

    from fastapi import HTTPException
    from psycopg_pool import AsyncConnectionPool

    from api.routers import sessions

    with psycopg.connect(db, autocommit=True) as su:
        su.execute("UPDATE meta.job_queue SET status='done' WHERE status IN ('queued','running')")
        cid, sid = _company(su)
        other, other_sid = _company(su)
        su.execute("UPDATE meta.job_queue SET status='running' WHERE session_id=%s", (sid,))
    api_url = psycopg.conninfo.make_conninfo(db, user="app_api", password="test-app-api")

    async def delete(company: str) -> dict:
        async with AsyncConnectionPool(api_url, min_size=1, max_size=1, open=False) as p:
            monkeypatch.setattr(sessions, "pool", lambda: p)
            return await sessions.delete_session(sid, SimpleNamespace(company_id=company, user_id=None))

    with pytest.raises(HTTPException) as busy:
        asyncio.run(delete(cid))
    assert busy.value.status_code == 409
    with psycopg.connect(db, autocommit=True) as su:
        su.execute("UPDATE meta.job_queue SET status='done' WHERE session_id=%s", (sid,))
    with pytest.raises(HTTPException) as hidden:  # another company cannot see the chat
        asyncio.run(delete(other))
    assert hidden.value.status_code == 404
    assert asyncio.run(delete(cid)) == {"deleted": sid}
    with psycopg.connect(db) as su:
        for where in ("core.chat_session WHERE id", "raw.import_event WHERE session_id",
                      "meta.workflow_run WHERE session_id", "meta.job_queue WHERE session_id"):
            assert su.execute(f"SELECT count(*) FROM {where}=%s", (sid,)).fetchone()[0] == 0, where  # noqa: S608
        assert su.execute("SELECT count(*) FROM core.sellin_line WHERE company_id=%s", (cid,)).fetchone()[0] == 0
        assert su.execute("SELECT count(*) FROM core.chat_session WHERE id=%s", (other_sid,)).fetchone()[0] == 1


# ------------------------------------------------------------------- phase 1b cutover


def test_rls_isolates_the_legacy_map_views(db):
    """pg_tables does not list views, so the cutover would have slipped past the scan above."""
    with psycopg.connect(db, autocommit=True) as su:
        a, _ = _company(su)
        b, _ = _company(su)
        su.execute("INSERT INTO core.channel (company_id, channel_code) VALUES (%s,'blinkit'),(%s,'blinkit')", (a, b))
        for cid in (a, b):
            su.execute("INSERT INTO core.city (company_id, city_code, name) VALUES (%s,'bangalore','Bangalore')", (cid,))
            su.execute("INSERT INTO core.city_alias (company_id, raw_value, city_id, source) "
                       "SELECT %s,'blr',city_id,'seed' FROM core.city WHERE company_id=%s", (cid, cid))
            su.execute("INSERT INTO core.product (company_id, sku_code) VALUES (%s,'SKU1')", (cid,))
            su.execute("INSERT INTO core.listing (company_id, product_id, channel_id, platform_item_id, match_method) "
                       "SELECT %s, p.product_id, c.channel_id, 'PI1', 'auto' FROM core.product p, core.channel c "
                       "WHERE p.company_id=%s AND c.company_id=%s", (cid, cid, cid))
    api_url = psycopg.conninfo.make_conninfo(db, user="app_api", password="test-app-api")
    with psycopg.connect(api_url) as conn, conn.transaction():
        conn.execute("SELECT set_config('app.company_id', %s, true)", (a,))
        for view in ("core.sku_crosswalk", "core.city_map"):
            own = conn.execute(f"SELECT count(*) FROM {view} WHERE company_id = %s", (a,)).fetchone()[0]  # noqa: S608
            other = conn.execute(f"SELECT count(*) FROM {view} WHERE company_id = %s", (b,)).fetchone()[0]  # noqa: S608
            assert own >= 1 and other == 0, view


def test_the_api_role_cannot_write_through_a_view(db):
    api_url = psycopg.conninfo.make_conninfo(db, user="app_api", password="test-app-api")
    with psycopg.connect(db, autocommit=True) as su:
        cid, _ = _company(su)
    with psycopg.connect(api_url) as conn:
        for view in ("core.sku_crosswalk", "core.city_map"):
            with pytest.raises(psycopg.Error), conn.transaction():
                conn.execute("SELECT set_config('app.company_id', %s, true)", (cid,))
                conn.execute(f"INSERT INTO {view} (company_id) VALUES (%s)", (cid,))  # noqa: S608


def test_masters_sync_learns_what_a_new_import_named(db):
    from worker import masters

    with psycopg.connect(db, autocommit=True) as su:
        cid, sid = _company(su)   # _company reads positionally, so dict_row comes after
        su.row_factory = dict_row
        ds = su.execute("SELECT import_id FROM raw.import_event WHERE company_id=%s", (cid,)).fetchone()["import_id"]
        su.execute("UPDATE core.sellin_line SET platform='blinkit', city='Bangalore' WHERE company_id=%s", (cid,))
        su.execute("INSERT INTO core.po_line (company_id, import_id, row_no, platform, po_number, facility, city, "
                   "platform_item_id, sku_code) VALUES (%s,%s,1,'zepto','PO1','BLR-DC','Bangalore','PI9','SKU2')",
                   (cid, ds))

        added = masters.sync(su, cid)
        assert added["channel"] >= 2 and added["city"] >= 1 and added["product"] >= 2

        codes = {r["channel_code"] for r in su.execute(
            "SELECT channel_code FROM core.channel WHERE company_id=%s", (cid,)).fetchall()}
        assert {"blinkit", "zepto"} <= codes
        # SKU1 and SKU2 are named only by the facts, never by a sku_master upload.
        prods = {r["sku_code"]: r["status"] for r in su.execute(
            "SELECT sku_code, status FROM core.product WHERE company_id=%s", (cid,)).fetchall()}
        assert prods == {"SKU1": "pending", "SKU2": "pending"}
        assert su.execute("SELECT count(*) FROM core.facility WHERE company_id=%s AND code='BLR-DC'",
                          (cid,)).fetchone()["count"] == 1
        # Idempotent: a second pass adds nothing and overwrites nothing.
        assert set(masters.sync(su, cid).values()) == {0}


def test_crosswalk_draft_then_confirm_lands_in_listing(db):
    from api.routers.crosswalk import CONFIRM_LISTING_SQL, ENSURE_CHANNEL_SQL, ENSURE_PRODUCT_SQL
    from worker.importer import DRAFT_LISTING_SQL

    with psycopg.connect(db, autocommit=True) as su:
        cid, _ = _company(su)
        su.row_factory = dict_row
        su.execute(ENSURE_CHANNEL_SQL, {"cid": cid, "platform": "blinkit"})
        su.execute(ENSURE_PRODUCT_SQL, {"cid": cid, "sku": "SKU1"})

        # A draft nobody can match is still recorded, as a pending listing.
        su.execute(DRAFT_LISTING_SQL, {"cid": cid, "platform": "blinkit", "pid": "PI1", "pname": "Thing 1",
                                       "sku": None, "mm": "review", "score": 0.5, "cands": None})
        row = su.execute("SELECT sku_code, match_method FROM core.sku_crosswalk WHERE company_id=%s "
                         "AND platform_item_id='PI1'", (cid,)).fetchone()
        assert row == {"sku_code": None, "match_method": "unmatched"}

        # Re-drafting the same item updates it in place rather than adding a second row.
        su.execute(DRAFT_LISTING_SQL, {"cid": cid, "platform": "blinkit", "pid": "PI1", "pname": "Thing 1",
                                       "sku": "SKU1", "mm": "auto", "score": 0.91, "cands": None})
        rows = su.execute("SELECT sku_code, match_method, score::float AS score FROM core.sku_crosswalk "
                          "WHERE company_id=%s",
                          (cid,)).fetchall()
        assert rows == [{"sku_code": "SKU1", "match_method": "auto", "score": 0.91}]

        # A manual confirmation wins, and a later draft must not undo it.
        su.execute(CONFIRM_LISTING_SQL, {"cid": cid, "platform": "blinkit", "pid": "PI1", "sku": "SKU1", "uid": None})
        su.execute(DRAFT_LISTING_SQL, {"cid": cid, "platform": "blinkit", "pid": "PI1", "pname": "Thing 1",
                                       "sku": None, "mm": "review", "score": 0.1, "cands": None})
        row = su.execute("SELECT sku_code, match_method FROM core.sku_crosswalk WHERE company_id=%s",
                         (cid,)).fetchone()
        assert row == {"sku_code": "SKU1", "match_method": "manual"}


# ------------------------------------------------------- phase 2 imports and facts


def _inbox(conn, cid, sha, name="f.csv"):
    return conn.execute("INSERT INTO raw.inbox_file (company_id, content_sha256, byte_size, original_filename, "
                        "storage_key) VALUES (%s,%s,1,%s,'k') RETURNING inbox_file_id",
                        (cid, sha, name)).fetchone()["inbox_file_id"]


def test_the_same_bytes_return_the_first_import_event(db):
    """Acceptance: import the same file twice; the second writes no rows."""
    with psycopg.connect(db, autocommit=True) as su:
        cid, sid = _company(su)
        su.row_factory = dict_row
        sha = uuid.uuid4().hex
        fid = _inbox(su, cid, sha, "september.csv")
        first = su.execute("INSERT INTO raw.import_event (company_id, inbox_file_id, session_id, status) "
                           "VALUES (%s,%s,%s,'ready') RETURNING import_id", (cid, fid, sid)).fetchone()["import_id"]

        # Same content, different filename: identity is the hash, never the name.
        dup = su.execute("""SELECT e.import_id FROM raw.inbox_file f
                            JOIN raw.import_event e ON e.inbox_file_id = f.inbox_file_id
                            WHERE f.content_sha256=%s AND e.status NOT IN ('failed','duplicate')
                            ORDER BY e.started_at DESC LIMIT 1""", (sha,)).fetchone()
        assert dup["import_id"] == first

        before = su.execute("SELECT count(*) FROM raw.import_event WHERE company_id=%s", (cid,)).fetchone()["count"]
        with pytest.raises(psycopg.errors.UniqueViolation):
            _inbox(su, cid, sha, "september (1).csv")
        assert su.execute("SELECT count(*) FROM raw.import_event WHERE company_id=%s",
                          (cid,)).fetchone()["count"] == before


def test_an_unseen_store_registers_itself_and_keeps_the_row(db):
    """Acceptance: a market row naming an unknown store never disappears."""
    from worker import masters, resolve

    with psycopg.connect(db, autocommit=True) as su:
        cid, sid = _company(su)
        su.row_factory = dict_row
        fid = _inbox(su, cid, uuid.uuid4().hex)
        imp = su.execute("INSERT INTO raw.import_event (company_id, inbox_file_id, session_id, status, template, "
                         "module) VALUES (%s,%s,%s,'ready','market_category_insight','market') RETURNING import_id",
                         (cid, fid, sid)).fetchone()["import_id"]
        su.execute("""INSERT INTO core.market_daily (company_id, import_id, row_no, platform, market_date,
                      variant_id, platform_item_id, sku_code, store_raw)
                      VALUES (%s,%s,1,'blinkit','2026-09-01','V1','PI1','SKU1','BLR Koramangala 3')""", (cid, imp))
        masters.sync(su, cid)
        out = resolve.run(su, cid, str(imp))

        assert out["dark_stores_registered"] == 1
        store = su.execute("SELECT raw_name, city_id, first_seen, last_seen, lifecycle FROM core.dark_store "
                           "WHERE company_id=%s", (cid,)).fetchone()
        assert store["raw_name"] == "BLR Koramangala 3"
        assert store["city_id"] is None, "the feed never said which city; inventing one would be worse"
        assert store["first_seen"].isoformat() == "2026-09-01" and store["lifecycle"] == "active"
        alias = su.execute("SELECT raw_value, dark_store_id FROM core.dark_store_alias WHERE company_id=%s",
                           (cid,)).fetchone()
        assert alias["raw_value"] == "BLR Koramangala 3" and alias["dark_store_id"] is not None

        # The row is still there, now linked to the store, and queued because it has no city.
        row = su.execute("SELECT dark_store_id, channel_id FROM core.market_daily WHERE company_id=%s",
                         (cid,)).fetchone()
        assert row["dark_store_id"] is not None and row["channel_id"] is not None
        reasons = {r["reason"] for r in su.execute(
            "SELECT reason FROM raw.quarantine_row WHERE company_id=%s AND resolved_at IS NULL", (cid,)).fetchall()}
        assert "unresolved_store" in reasons

        # Giving the store a city clears the queue item; nothing is deleted.
        su.execute("INSERT INTO core.city (company_id, city_code, name) VALUES (%s,'bangalore','Bangalore')", (cid,))
        su.execute("UPDATE core.dark_store SET city_id = (SELECT city_id FROM core.city WHERE company_id=%s) "
                   "WHERE company_id=%s", (cid, cid))
        resolve.quarantine(su, cid, str(imp))
        open_now = su.execute("SELECT count(*) FROM raw.quarantine_row WHERE company_id=%s AND reason="
                              "'unresolved_store' AND resolved_at IS NULL", (cid,)).fetchone()["count"]
        assert open_now == 0
        assert su.execute("SELECT count(*) FROM core.market_daily WHERE company_id=%s",
                          (cid,)).fetchone()["count"] == 1


def test_a_fact_that_cannot_resolve_is_quarantined_not_dropped(db):
    from worker import resolve

    with psycopg.connect(db, autocommit=True) as su:
        cid, sid = _company(su)
        su.row_factory = dict_row
        fid = _inbox(su, cid, uuid.uuid4().hex)
        imp = su.execute("INSERT INTO raw.import_event (company_id, inbox_file_id, session_id, status, template) "
                         "VALUES (%s,%s,%s,'ready','erp_sales_orders') RETURNING import_id",
                         (cid, fid, sid)).fetchone()["import_id"]
        su.execute("""INSERT INTO core.sellin_line (company_id, import_id, row_no, order_date, sku_code,
                      line_key, ship_city_raw, city) VALUES (%s,%s,2,'2026-09-02','GHOST-SKU','k2','Nowhere','Other')""",
                   (cid, imp))
        resolve.run(su, cid, str(imp))
        q = {r["reason"] for r in su.execute("SELECT reason FROM raw.quarantine_row WHERE import_id=%s AND "
                                             "row_num=2 AND resolved_at IS NULL", (imp,)).fetchall()}
        assert q == {"unmatched_item", "unresolved_city"}
        assert su.execute("SELECT count(*) FROM core.sellin_line WHERE import_id=%s AND row_no=2",
                          (imp,)).fetchone()["count"] == 1, "the row was dropped instead of parked"
        # Re-running does not park it twice.
        resolve.run(su, cid, str(imp))
        assert su.execute("SELECT count(*) FROM raw.quarantine_row WHERE import_id=%s AND row_num=2 AND "
                          "resolved_at IS NULL", (imp,)).fetchone()["count"] == 2


def _seed_sellin_raw(su, cid, sid, rows):
    """An erp_sales_orders import whose raw rows are already in raw.raw_record."""
    import json

    fid = _inbox(su, cid, uuid.uuid4().hex, "orders.csv")
    imp = su.execute(
        """INSERT INTO raw.import_event (company_id, inbox_file_id, session_id, status, template, module, proposal)
           VALUES (%s,%s,%s,'ready','erp_sales_orders','sellin',%s) RETURNING import_id""",
        (cid, fid, sid, json.dumps({"sheets": [{"sheet": "Sheet1", "header_row": 1}]}))).fetchone()["import_id"]
    for n, r in enumerate(rows, start=2):
        su.execute("INSERT INTO raw.raw_record (company_id, import_id, sheet, row_no, data) VALUES (%s,%s,'Sheet1',%s,%s)",
                   (cid, imp, n, json.dumps(r)))
    vid = su.execute("INSERT INTO core.field_mapping_version (company_id, file_type, version) "
                     "VALUES (%s,'erp_sales_orders',1) RETURNING id", (cid,)).fetchone()["id"]
    fields = {"SalesOrder ID": "so_id", "Order Date": "order_date", "Status": "so_status",
              "Customer Name": "customer_name", "SKU": "sku_code", "QuantityOrdered": "qty_ordered",
              "Branch ID": "branch_id", "Ship City": "ship_city"}
    for src, var in fields.items():
        su.execute("INSERT INTO core.field_mapping (company_id, version_id, source_sheet, source_field, variable, "
                   "state) VALUES (%s,%s,'Sheet1',%s,%s,'confirmed')", (cid, vid, src, var))
    su.execute("UPDATE raw.import_event SET mapping_version_id=%s WHERE import_id=%s", (vid, imp))
    return str(imp)


ROWS = [
    {"SalesOrder ID": "SO-1", "Order Date": "2026-09-01", "Status": "Invoiced", "Customer Name": "Blinkit Pvt Ltd",
     "SKU": "SKU1", "QuantityOrdered": "10", "Branch ID": "B1", "Ship City": "Bengaluru"},
    {"SalesOrder ID": "SO-2", "Order Date": "2026-09-02", "Status": "Invoiced", "Customer Name": "Zepto Marketplace",
     "SKU": "SKU2", "QuantityOrdered": "4", "Branch ID": "B1", "Ship City": "Hyderabad"},
]


def test_rebuilding_resolved_twice_is_byte_identical(db):
    """Acceptance for invariant 10: Resolved is derived, so a rebuild must reproduce it."""
    from core.plan_config import PlanConfig
    from scripts.rebuild_resolved import digest
    from worker.rebuild import rebuild_all

    with psycopg.connect(db, autocommit=True) as su:
        cid, sid = _company(su)
        su.row_factory = dict_row
        su.execute("DELETE FROM raw.import_event WHERE company_id=%s", (cid,))  # the fixture's rawless import
        _seed_sellin_raw(su, cid, sid, ROWS)
        cfg = PlanConfig.load()

        first = rebuild_all(su, cid, cfg)
        assert first["rows_written"] == len(ROWS), first
        # Every import had raw rows to rebuild from. Without this, comparing before with
        # after would be comparing a table with itself and calling that agreement.
        assert first["no_raw"] == [] and first["rebuilt"] == first["imports"], first
        d1 = {t: digest(su, cid, t) for t in ("sellin_line", "po_line", "stock_snapshot", "market_daily")}
        assert d1["sellin_line"][0] == len(ROWS)

        rebuild_all(su, cid, cfg)
        d2 = {t: digest(su, cid, t) for t in d1}
        assert d2 == d1, f"rebuild is not reproducible:\n{d1}\n{d2}"
        # Not vacuous: the digest covers every column, including the surrogate key, and a
        # row edited by hand comes back as it was — which is what --check compares.
        su.execute("UPDATE core.sellin_line SET qty_ordered = qty_ordered + 1 WHERE company_id=%s", (cid,))
        drifted = digest(su, cid, "sellin_line")
        assert drifted != d1["sellin_line"]
        assert rebuild_all(su, cid, cfg)["rows_written"] == len(ROWS)
        assert digest(su, cid, "sellin_line") == d1["sellin_line"], "a rebuild must repair a hand-edited row"


def test_an_import_with_no_raw_rows_is_reported_not_counted_as_agreement(db):
    """--check must not read 'nothing was rebuilt' as 'the rebuild matched'."""
    from core.plan_config import PlanConfig
    from worker.rebuild import rebuild_all

    with psycopg.connect(db, autocommit=True) as su:
        cid, sid = _company(su)
        su.row_factory = dict_row
        # One import, declared ready, with nothing in raw.raw_record behind it.
        out = rebuild_all(su, cid, PlanConfig.load())
        assert len(out["no_raw"]) == 1 and out["rebuilt"] == 0, out
        # Its facts are untouched, so a naive before/after comparison would read as a match.
        assert su.execute("SELECT count(*) FROM core.sellin_line WHERE company_id=%s",
                          (cid,)).fetchone()["count"] == 1


def test_rebuild_reads_raw_not_storage(db):
    """The rebuild never touches the object store: the raw rows are the source."""
    from core.plan_config import PlanConfig
    from worker.rebuild import rebuild_all, source_sheets

    with psycopg.connect(db, autocommit=True) as su:
        cid, sid = _company(su)
        su.row_factory = dict_row
        su.execute("DELETE FROM raw.import_event WHERE company_id=%s", (cid,))
        imp = _seed_sellin_raw(su, cid, sid, ROWS)
        sheets = source_sheets(su, imp)
        assert [s.sheet for s in sheets] == ["Sheet1"]
        assert sheets[0].header_row == 1 and list(sheets[0].frame.index) == [2, 3]
        rebuild_all(su, cid, PlanConfig.load())
        got = su.execute("SELECT so_id, sku_code, qty_ordered, platform, city, qty_uom, import_id "
                         "FROM core.sellin_line WHERE company_id=%s ORDER BY so_id", (cid,)).fetchall()
        assert [r["so_id"] for r in got] == ["SO-1", "SO-2"]
        assert [r["qty_ordered"] for r in got] == [10, 4]
        assert {r["qty_uom"] for r in got} == {"each"}
        assert all(str(r["import_id"]) == imp for r in got)


# ------------------------------------------------------------------ phase 3 screens


def _api(db, monkeypatch):
    """Call the browse handlers as the API role, so RLS applies exactly as in production."""
    import asyncio
    from types import SimpleNamespace

    from psycopg_pool import AsyncConnectionPool

    from api.routers import browse

    api_url = psycopg.conninfo.make_conninfo(db, user="app_api", password="test-app-api")

    def call(fn, *args, company, **kw):
        async def go():
            async with AsyncConnectionPool(api_url, min_size=1, max_size=1, open=False) as p:
                monkeypatch.setattr(browse, "pool", lambda: p)
                return await fn(*args, user=SimpleNamespace(company_id=company, user_id=None), **kw)
        return asyncio.run(go())

    return browse, call


def _stock_a_company(su):
    cid, sid = _company(su)
    su.execute("INSERT INTO core.channel (company_id, channel_code, name) VALUES (%s,'blinkit','Blinkit')", (cid,))
    su.execute("INSERT INTO core.city (company_id, city_code, name) VALUES (%s,'bangalore','Bangalore')", (cid,))
    su.execute("INSERT INTO core.product (company_id, sku_code, name) VALUES (%s,'SKU1','Thing')", (cid,))
    su.execute("""INSERT INTO core.listing (company_id, product_id, channel_id, platform_item_id, match_method)
                  SELECT %s, p.product_id, c.channel_id, 'PI1', 'auto' FROM core.product p, core.channel c
                  WHERE p.company_id=%s AND c.company_id=%s""", (cid, cid, cid))
    su.execute("""UPDATE core.sellin_line SET platform='blinkit', city='Bangalore', ship_city_raw='Bengaluru',
                  channel_id=(SELECT channel_id FROM core.channel WHERE company_id=%s),
                  city_id=(SELECT city_id FROM core.city WHERE company_id=%s),
                  product_id=(SELECT product_id FROM core.product WHERE company_id=%s)
                  WHERE company_id=%s""", (cid, cid, cid, cid))
    return cid, sid


def test_one_table_endpoint_serves_data_links_and_masters(db, monkeypatch):
    with psycopg.connect(db, autocommit=True) as su:
        cid, _ = _stock_a_company(su)
    browse, call = _api(db, monkeypatch)

    out = call(browse.browse, "modules", "sales", company=cid)
    assert out["total"] == 1 and out["rows"][0]["sku_code"] == "SKU1"
    assert "import_id" in out["columns"], "a data row must link to its import event"
    assert out["rows"][0]["channel_code"] == "blinkit" and out["rows"][0]["city"] == "Bangalore"

    # The same shape comes back for every family, which is what lets one component read it.
    for family, name in (("modules", "sku"), ("modules", "channel"), ("modules", "geography")):
        o = call(browse.browse, family, name, company=cid)
        assert set(o) >= {"total", "columns", "rows", "editable", "archivable"}, (family, name)
        assert o["total"] >= 1, (family, name)


def test_filters_are_query_parameters_and_actually_filter(db, monkeypatch):
    with psycopg.connect(db, autocommit=True) as su:
        cid, _ = _stock_a_company(su)
    browse, call = _api(db, monkeypatch)

    assert call(browse.browse, "modules", "sales", company=cid, channel="blinkit")["total"] == 1
    assert call(browse.browse, "modules", "sales", company=cid, channel="zepto")["total"] == 0
    assert call(browse.browse, "modules", "sales", company=cid, city="bangalore")["total"] == 1
    assert call(browse.browse, "modules", "sales", company=cid, period="2026-09")["total"] == 1
    assert call(browse.browse, "modules", "sales", company=cid, period="2026-10")["total"] == 0
    assert call(browse.browse, "modules", "sales", company=cid, sku="SKU1")["total"] == 1
    with pytest.raises(HTTPException) as bad:
        call(browse.browse, "modules", "sales", company=cid, period="2026/09")
    assert bad.value.status_code == 400


def test_an_unknown_relation_is_a_404_not_a_query(db, monkeypatch):
    with psycopg.connect(db, autocommit=True) as su:
        cid, _ = _company(su)
    browse, call = _api(db, monkeypatch)
    for family, name in (("modules", "sales; DROP TABLE core.company"), ("modules", "nope"), ("nope", "sku")):
        with pytest.raises(HTTPException) as e:
            call(browse.browse, family, name, company=cid)
        assert e.value.status_code == 404
    with psycopg.connect(db) as su:
        assert su.execute("SELECT count(*) FROM core.company").fetchone()[0] >= 1


def test_archiving_a_master_retires_it_and_deletes_nothing(db, monkeypatch):
    with psycopg.connect(db, autocommit=True) as su:
        cid, _ = _stock_a_company(su)
        su.row_factory = dict_row
        pid = su.execute("SELECT product_id FROM core.product WHERE company_id=%s", (cid,)).fetchone()["product_id"]
    browse, call = _api(db, monkeypatch)

    call(browse.archive, "modules", "sku", str(pid), company=cid)
    with psycopg.connect(db, row_factory=dict_row) as su:
        prod = su.execute("SELECT archived_at, status FROM core.product WHERE product_id=%s", (pid,)).fetchone()
        assert prod is not None, "archive must retire the row, not delete it"
        assert prod["archived_at"] is not None and prod["status"] == "discontinued"
    # Archived rows leave the default view but are still reachable.
    assert call(browse.browse, "modules", "sku", company=cid)["total"] == 0
    assert call(browse.browse, "modules", "sku", company=cid, include_archived=True)["total"] == 1


def test_masters_can_be_created_and_edited_but_only_on_listed_columns(db, monkeypatch):
    from api.routers.browse import MasterRow

    with psycopg.connect(db, autocommit=True) as su:
        cid, _ = _company(su)
    browse, call = _api(db, monkeypatch)

    made = call(browse.create_master, "geography",
                MasterRow(values={"city_code": "pune", "name": "Pune", "tier": "tier1"}), company=cid)
    call(browse.edit_master, "geography", made["created"], MasterRow(values={"tier": "metro"}), company=cid)
    row = call(browse.browse, "modules", "geography", company=cid)["rows"][0]
    assert row["city_code"] == "pune" and row["tier"] == "metro"

    # A column the registry does not list cannot be written, whatever the caller sends.
    for body in (MasterRow(values={"company_id": str(uuid.uuid4())}), MasterRow(values={"city_id": "x"})):
        with pytest.raises(HTTPException) as e:
            call(browse.edit_master, "geography", made["created"], body, company=cid)
        assert e.value.status_code == 400


def test_review_is_four_queues_over_one_shape(db, monkeypatch):
    with psycopg.connect(db, autocommit=True) as su:
        cid, sid = _stock_a_company(su)
        su.row_factory = dict_row
        su.execute("UPDATE core.listing SET product_id=NULL, match_method='unmatched' WHERE company_id=%s", (cid,))
        su.execute("""INSERT INTO core.dark_store (company_id, channel_id, raw_name)
                      SELECT %s, channel_id, 'BLR Store 9' FROM core.channel WHERE company_id=%s""", (cid, cid))
    browse, call = _api(db, monkeypatch)

    counts = {q["queue"]: q["count"] for q in call(browse.review_counts, company=cid)["queues"]}
    assert set(counts) == {"unmatched_items", "unresolved_stores", "unresolved_cities", "unmapped_routes"}
    assert counts["unmatched_items"] == 1 and counts["unresolved_stores"] == 1

    for queue in counts:
        page = call(browse.review_queue, queue, company=cid)
        assert set(page) >= {"total", "columns", "rows", "writes"}, queue

    # Resolving writes a row; it never deletes the thing being resolved.
    from api.routers.browse import Resolution

    store = call(browse.review_queue, "unresolved_stores", company=cid)["rows"][0]
    call(browse.review_resolve, "unresolved_stores", [Resolution(id=store["id"], value="bangalore")], company=cid)
    assert call(browse.review_counts, company=cid)["queues"][1]["count"] == 0
    with psycopg.connect(db) as su:
        assert su.execute("SELECT count(*) FROM core.dark_store WHERE company_id=%s", (cid,)).fetchone()[0] == 1

    item = call(browse.review_queue, "unmatched_items", company=cid)["rows"][0]
    call(browse.review_resolve, "unmatched_items", [Resolution(id=item["id"], value="SKU1")], company=cid)
    assert call(browse.review_queue, "unmatched_items", company=cid)["total"] == 0


def test_readiness_names_the_channel_the_field_and_the_signal(db, monkeypatch):
    with psycopg.connect(db, autocommit=True) as su:
        cid, _ = _stock_a_company(su)
        su.execute("""INSERT INTO core.feed_capability (company_id, channel_id, feed_type, carries_price,
                      carries_presence, carries_stock_status, carries_store_grain)
                      SELECT %s, channel_id, 'sellin', true, false, false, false
                      FROM core.channel WHERE company_id=%s""", (cid, cid))
    browse, call = _api(db, monkeypatch)
    ch = call(browse.readiness, company=cid)["channels"][0]
    assert ch["channel"] == "blinkit" and ch["feeds"] == ["sellin"]
    gaps = {g["field"]: g for g in ch["gaps"]}
    assert set(gaps) == {"carries_presence", "carries_stock_status", "carries_store_grain"}
    assert "blinkit" in gaps["carries_store_grain"]["statement"]
    assert "store-level allocation" in gaps["carries_store_grain"]["statement"]


# --------------------------------------------------------- phase 4 snapshot and exports


def _run(su, cid, sid):
    return su.execute("INSERT INTO meta.workflow_run (company_id, session_id, target_month, \"trigger\", status) "
                      "VALUES (%s,%s,'2026-11-01','chat','succeeded') RETURNING id", (cid, sid)).fetchone()["id"]


def test_a_frozen_snapshot_cannot_be_changed(db):
    """Phase 4: plan_snapshot_* is immutable, and the database is what enforces it."""
    with psycopg.connect(db, autocommit=True) as su:
        cid, sid = _company(su)
        su.row_factory = dict_row
        snap = su.execute("""INSERT INTO meta.workspace_snapshot (company_id, session_id, import_ids, storage_prefix)
                             VALUES (%s,%s,'{}','p/1') RETURNING id""", (cid, sid)).fetchone()["id"]
        for stmt, args in (("UPDATE meta.workspace_snapshot SET storage_prefix='p/2' WHERE id=%s", (snap,)),
                           ("DELETE FROM meta.workspace_snapshot WHERE id=%s", (snap,))):
            with pytest.raises(psycopg.errors.RaiseException):
                su.execute(stmt, args)
        assert su.execute("SELECT storage_prefix FROM meta.workspace_snapshot WHERE id=%s",
                          (snap,)).fetchone()["storage_prefix"] == "p/1"


def test_an_export_records_its_checksum_and_regenerating_matches(db):
    """Acceptance: regenerating from a snapshot produces a byte-identical file."""
    import asyncio

    from api.services import exports as svc

    payload = b"plan,bytes,from,the,frozen,snapshot\n1,2,3,4,5\n"
    with psycopg.connect(db, autocommit=True) as su:
        cid, sid = _company(su)
        su.row_factory = dict_row
        run = _run(su, cid, sid)

    api_url = psycopg.conninfo.make_conninfo(db, user="app_api", password="test-app-api")

    async def generate(data: bytes) -> dict:
        from psycopg_pool import AsyncConnectionPool
        async with AsyncConnectionPool(api_url, min_size=1, max_size=1, open=False) as p, p.connection() as conn:
            async with conn.transaction(), conn.cursor(row_factory=dict_row) as cur:
                await cur.execute("SELECT set_config('app.company_id', %s, true)", (cid,))
                claimed = await svc.claim(cur, cid, str(run), "plan_xlsx", 1, None)
                if not claimed["started"]:
                    return {"already_running": True, **claimed}
                return {"already_running": False, **await svc.finish(cur, claimed["id"], data)}

    first = asyncio.run(generate(payload))
    assert first["checksum"] == svc.checksum(payload) and first["byte_size"] == len(payload)
    second = asyncio.run(generate(payload))
    assert second["checksum"] == first["checksum"], "the same snapshot produced different bytes"
    # A different contract would be a different artifact, so the checksum must move with it.
    assert svc.checksum(payload + b"x") != first["checksum"]


def test_a_duplicate_export_request_returns_the_running_job(db):
    """Acceptance: a duplicate request returns the running job rather than starting a second."""
    import asyncio

    from psycopg_pool import AsyncConnectionPool

    from api.services import exports as svc

    with psycopg.connect(db, autocommit=True) as su:
        cid, sid = _company(su)
        su.row_factory = dict_row
        run = _run(su, cid, sid)
    api_url = psycopg.conninfo.make_conninfo(db, user="app_api", password="test-app-api")

    async def two_claims():
        async with AsyncConnectionPool(api_url, min_size=1, max_size=1, open=False) as p, p.connection() as conn:
            async with conn.transaction(), conn.cursor(row_factory=dict_row) as cur:
                await cur.execute("SELECT set_config('app.company_id', %s, true)", (cid,))
                a = await svc.claim(cur, cid, str(run), "plan_xlsx", None, None)
                b = await svc.claim(cur, cid, str(run), "plan_xlsx", None, None)
                return a, b

    a, b = asyncio.run(two_claims())
    assert a["started"] is True and b["started"] is False
    assert a["id"] == b["id"], "a second request started a second job"
    with psycopg.connect(db) as su:
        assert su.execute("SELECT count(*) FROM core.export_artifact WHERE run_id=%s", (run,)).fetchone()[0] == 1


def test_delivering_and_acknowledging_are_separate_steps(db, monkeypatch):
    import asyncio
    from types import SimpleNamespace

    from psycopg_pool import AsyncConnectionPool

    from api.routers import exports as router

    with psycopg.connect(db, autocommit=True) as su:
        cid, sid = _company(su)
        su.row_factory = dict_row
        run = _run(su, cid, sid)
        eid = su.execute("""INSERT INTO core.export_artifact (company_id, run_id, artifact_type, contract_version,
                            checksum, status) VALUES (%s,%s,'plan_xlsx','1.0','abc','generated')
                            RETURNING export_id""", (cid, run)).fetchone()["export_id"]
    api_url = psycopg.conninfo.make_conninfo(db, user="app_api", password="test-app-api")
    user = SimpleNamespace(company_id=cid, user_id=None)

    def call(fn, *args, **kw):
        async def go():
            async with AsyncConnectionPool(api_url, min_size=1, max_size=1, open=False) as p:
                monkeypatch.setattr(router, "pool", lambda: p)
                return await fn(*args, user=user, **kw)
        return asyncio.run(go())

    # Acknowledging before delivery is refused: they are separate actions, in order.
    with pytest.raises(HTTPException) as early:
        call(router.outcome, str(eid), router.Outcome(status="acknowledged"))
    assert early.value.status_code == 409

    assert call(router.deliver, str(eid), router.Delivery(destination="sftp://ops", consumer="ops"))["status"] \
        == "delivered"
    assert call(router.outcome, str(eid), router.Outcome(status="acknowledged"))["status"] == "acknowledged"

    detail = call(router.export_detail, str(eid))
    assert detail["contract_version"] == "1.0" and detail["checksum"] == "abc"
    assert detail["destination"] == "sftp://ops" and detail["delivered_at"] is not None
    with pytest.raises(HTTPException) as reason:
        call(router.outcome, str(eid), router.Outcome(status="rejected"))
    assert reason.value.status_code == 400


def test_an_allocated_plan_line_must_name_its_rule(db):
    """Phase 4: a line produced through an allocation rule says so, or it is not a line."""
    with psycopg.connect(db, autocommit=True) as su:
        cid, sid = _company(su)
        su.row_factory = dict_row
        run = _run(su, cid, sid)
        base = ("INSERT INTO core.dp_output (company_id, run_id, line_id, sku_code, city, platform, final_dp, "
                "grain, allocated, allocation_rule_id) VALUES (%s,%s,%s,'SKU1','Bangalore','blinkit',10,%s,%s,%s)")
        su.execute(base, (cid, run, "L1", "city", False, None))
        with pytest.raises(psycopg.errors.CheckViolation):
            su.execute(base, (cid, run, "L2", "dc", True, None))
        rule = su.execute("INSERT INTO core.allocation_rule (company_id, name, method) "
                          "VALUES (%s,'city share','city_share') RETURNING rule_id", (cid,)).fetchone()["rule_id"]
        su.execute(base, (cid, run, "L3", "dc", True, rule))
        rows = {r["line_id"]: r for r in su.execute(
            "SELECT line_id, grain, allocated, qty_uom FROM core.dp_output WHERE run_id=%s", (run,)).fetchall()}
        assert rows["L1"]["grain"] == "city" and rows["L1"]["allocated"] is False
        assert rows["L3"]["grain"] == "dc" and rows["L3"]["allocated"] is True
        assert {r["qty_uom"] for r in rows.values()} == {"each"}


def test_data_imported_in_one_chat_is_visible_to_another(db):
    """The workspace is the company's, not the conversation's."""
    from worker.snapshots import ready_datasets

    with psycopg.connect(db, autocommit=True) as su:
        cid, chat_a = _company(su)
        su.row_factory = dict_row
        chat_b = su.execute("INSERT INTO core.chat_session (company_id, title) VALUES (%s,'second') "
                            "RETURNING id::text AS id", (cid,)).fetchone()["id"]
        # One ready import, uploaded in chat A only.
        fid = _inbox(su, cid, uuid.uuid4().hex, "orders.csv")
        su.execute("INSERT INTO raw.import_event (company_id, inbox_file_id, session_id, status, template) "
                   "VALUES (%s,%s,%s,'ready','erp_sales_orders')", (cid, fid, chat_a))

        seen_from_a = {d["id"] for d in ready_datasets(su, cid, chat_a)}
        seen_from_b = {d["id"] for d in ready_datasets(su, cid, chat_b)}
        assert seen_from_a == seen_from_b and len(seen_from_b) >= 1, (seen_from_a, seen_from_b)

    # Another company's import never crosses over.
    with psycopg.connect(db, autocommit=True) as su:
        other, other_chat = _company(su)
        su.row_factory = dict_row
        ofid = _inbox(su, other, uuid.uuid4().hex, "theirs.csv")
        su.execute("INSERT INTO raw.import_event (company_id, inbox_file_id, session_id, status, template) "
                   "VALUES (%s,%s,%s,'ready','erp_sales_orders')", (other, ofid, other_chat))
        mine = {d["id"] for d in ready_datasets(su, cid, chat_a)}
        theirs = {d["id"] for d in ready_datasets(su, other, other_chat)}
        assert mine and theirs and not (mine & theirs), "a company saw another company's import"


def test_an_import_needs_no_chat(db):
    """Importing is not a conversation: data can arrive without one and still be usable."""
    from worker.snapshots import ready_datasets

    with psycopg.connect(db, autocommit=True) as su:
        cid, chat = _company(su)
        su.row_factory = dict_row
        fid = _inbox(su, cid, uuid.uuid4().hex, "workspace.csv")
        imp = su.execute("INSERT INTO raw.import_event (company_id, inbox_file_id, session_id, status, template) "
                         "VALUES (%s,%s,NULL,'ready','erp_sales_orders') RETURNING import_id::text AS id",
                         (cid, fid)).fetchone()["id"]
        assert imp in {d["id"] for d in ready_datasets(su, cid, chat)}, \
            "an import made outside a chat is invisible to it"

        # Deleting the chat it was not attached to leaves it alone.
        su.execute("DELETE FROM core.chat_session WHERE id=%s", (chat,))
        assert su.execute("SELECT count(*) FROM raw.import_event WHERE import_id=%s",
                          (imp,)).fetchone()["count"] == 1
