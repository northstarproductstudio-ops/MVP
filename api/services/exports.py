"""Phase 4: an export is an artifact with a checksum, not just a download.

Generating one records a row in core.export_artifact: which run it came from, which
contract version produced it, when, and the sha256 of the bytes. Regenerating the same
artifact from the same frozen snapshot must produce the same checksum — that is the whole
point of freezing the snapshot, and the phase-4 test asserts it.

Delivery is deliberately not implemented. The columns are here, the status moves when
someone marks it, and there is no worker, no retry and no acknowledgement polling: the
brief puts that machinery out of scope, so pretending otherwise would be worse than the
gap. Regenerate and deliver are separate calls because they are separate decisions.
"""

from __future__ import annotations

import hashlib
from typing import Any

import psycopg

# Bumped when the shape of a generated file changes. Two artifacts with the same contract
# version and the same snapshot are expected to be byte-identical; across versions they
# are not, which is why the version is stored beside the checksum.
CONTRACT_VERSION = "1.0"

# Only what this build can actually render. order_plan_csv is in the schema's CHECK
# because the column outlives this list, but nothing here claims to produce it.
TYPES = ("plan_xlsx", "reasoning_xlsx", "reasoning_csv")


def checksum(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


async def claim(cur: psycopg.AsyncCursor[Any], company_id: str, run_id: str, artifact_type: str,
                report_version: int | None, requested_by: str | None) -> dict[str, Any]:
    """Start an export, or hand back the one already running.

    The in-flight unique index does the deciding, so two requests racing cannot both win:
    the loser reads the winner's row instead of starting a second job.
    """
    if artifact_type not in TYPES:
        raise ValueError(f"unknown artifact type: {artifact_type}")
    await cur.execute(
        """INSERT INTO core.export_artifact (company_id, run_id, artifact_type, contract_version,
                                             report_version, checksum, status, requested_by)
           -- checksum is filled in by finish(); it is empty only while the job is in flight
           VALUES (%s,%s,%s,%s,%s,'','generating',%s)
           ON CONFLICT (run_id, artifact_type, coalesce(report_version, -1)) WHERE status = 'generating'
           DO NOTHING
           RETURNING export_id::text AS id, status""",
        (company_id, run_id, artifact_type, CONTRACT_VERSION, report_version, requested_by))
    row = await cur.fetchone()
    if row:
        return {**dict(row), "started": True}
    await cur.execute(
        """SELECT export_id::text AS id, status FROM core.export_artifact
           WHERE run_id=%s AND artifact_type=%s AND coalesce(report_version,-1)=coalesce(%s,-1)
             AND status='generating'""", (run_id, artifact_type, report_version))
    existing = await cur.fetchone()
    if not existing:  # the other request finished between the insert and this read
        return await claim(cur, company_id, run_id, artifact_type, report_version, requested_by)
    return {**dict(existing), "started": False}


async def finish(cur: psycopg.AsyncCursor[Any], export_id: str, data: bytes,
                 storage_key: str | None = None) -> dict[str, Any]:
    """Record the bytes that were produced. The checksum is what callers compare."""
    digest = checksum(data)
    await cur.execute(
        """UPDATE core.export_artifact
           SET status='generated', checksum=%s, byte_size=%s, storage_key=%s, generated_at=now()
           WHERE export_id=%s RETURNING export_id::text AS id, checksum, byte_size, contract_version""",
        (digest, len(data), storage_key, export_id))
    row = await cur.fetchone()
    if not row:
        raise LookupError("export not found")
    return dict(row)


async def abandon(cur: psycopg.AsyncCursor[Any], export_id: str, reason: str) -> None:
    """A generation that failed must not hold the in-flight slot for ever."""
    await cur.execute("UPDATE core.export_artifact SET status='rejected', rejection_reason=%s "
                      "WHERE export_id=%s AND status='generating'", (reason[:500], export_id))
