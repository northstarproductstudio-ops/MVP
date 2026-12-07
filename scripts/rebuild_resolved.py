"""Rebuild every resolved table from raw plus the current masters.

    python scripts/rebuild_resolved.py --check     # read-only: compare, then roll back
    python scripts/rebuild_resolved.py             # write: rebuild for real
    python scripts/rebuild_resolved.py --digest    # write, and print a digest per table

Reads DATABASE_URL_SESSION from the environment or from the repo's .env.

--check is the one to run first, and the one the phase-2 acceptance asks for: it digests
each resolved table as it stands, rebuilds inside a transaction, digests again, reports
any difference and then rolls back. Nothing is written, so a mismatch is a finding to look
at rather than damage already done.

Without --check the rebuild commits. That is a real rewrite of every resolved fact row for
the companies named, so take a copy first.
"""

from __future__ import annotations

import argparse
import hashlib
import os
import sys
from pathlib import Path
from typing import Any

import psycopg
from psycopg.rows import dict_row

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core.plan_config import PlanConfig  # noqa: E402
from scripts.migrate import _load_env  # noqa: E402
from worker.rebuild import FACT_TABLES, rebuild_all  # noqa: E402


def digest(conn: psycopg.Connection[Any], company_id: str, table: str) -> tuple[int, str]:
    """Order-independent content hash of one resolved table, every column included."""
    rows = conn.execute(
        f"SELECT md5(t::text) AS h FROM core.{table} t WHERE company_id = %s",  # noqa: S608
        (company_id,)).fetchall()
    hs = sorted(r["h"] for r in rows)
    return len(hs), hashlib.sha256("".join(hs).encode()).hexdigest()[:16]


def main() -> int:
    _load_env()
    ap = argparse.ArgumentParser()
    ap.add_argument("--company", help="company_id; default every company")
    ap.add_argument("--digest", action="store_true", help="print a content digest per table")
    ap.add_argument("--check", action="store_true",
                    help="read-only: rebuild in a transaction, report differences, roll back")
    args = ap.parse_args()
    url = os.environ.get("DATABASE_URL_SESSION")
    if not url:
        print("DATABASE_URL_SESSION is not set (export it, or put it in .env)", file=sys.stderr)
        return 2
    cfg = PlanConfig.load()
    differences = 0
    inconclusive = 0
    with psycopg.connect(url, prepare_threshold=None, row_factory=dict_row) as conn:
        ready = conn.execute("SELECT count(*) AS n FROM information_schema.tables "
                             "WHERE table_schema='raw' AND table_name='import_event'").fetchone()
        if not ready or not ready["n"]:
            print("This database has not had migrations 0008-0012 applied; there is nothing to rebuild from.",
                  file=sys.stderr)
            return 2
        ids = [args.company] if args.company else [
            r["company_id"] for r in conn.execute("SELECT company_id FROM core.company ORDER BY company_id").fetchall()]
        for cid in ids:
            before = {t: digest(conn, str(cid), t) for t in FACT_TABLES}
            out = rebuild_all(conn, str(cid), cfg)
            after = {t: digest(conn, str(cid), t) for t in FACT_TABLES}
            print(f"{cid}: {out['rebuilt']} of {out['imports']} imports rebuilt, {out['rows_written']} rows, "
                  f"{sum(out['resolve']['quarantined'].values())} quarantined")
            if out["no_raw"]:
                inconclusive += len(out["no_raw"])
                print(f"  {len(out['no_raw'])} import(s) have no rows in raw.raw_record, so nothing could be "
                      f"rebuilt from them. Whatever those imports wrote is left as it is.")
            if args.check or args.digest:
                print(f"  {'table':<22} {'rows now':>9} {'rebuilt':>9}  match")
                for t in FACT_TABLES:
                    same = before[t] == after[t]
                    differences += not same
                    print(f"  core.{t:<17} {before[t][0]:>9} {after[t][0]:>9}  "
                          f"{'yes' if same else 'NO  ' + before[t][1] + ' -> ' + after[t][1]}")
        if args.check:
            conn.rollback()
            print("\n--check: rolled back, nothing was written.")
            if differences:
                print(f"{differences} table(s) differ. That is the difference to look at — "
                      f"do not adjust the data to make it pass.")
            elif inconclusive:
                # Comparing a table nothing rebuilt against itself proves nothing, and
                # reporting that as agreement would be the worst kind of green.
                print(f"Tables matched, but {inconclusive} import(s) had no raw rows, so part of this "
                      f"comparison was against data the rebuild never touched. Not a pass.")
            else:
                print("Every table matched, and every import was rebuilt from its raw rows.")
        else:
            conn.commit()
    return 1 if (args.check and (differences or inconclusive)) else 0


if __name__ == "__main__":
    raise SystemExit(main())
