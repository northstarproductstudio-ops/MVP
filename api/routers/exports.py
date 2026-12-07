"""Phase 4: the export artifact log.

/exports lists what has been generated; /exports/{id} says which contract version made it,
its checksum, where it was meant to go and whether anyone has acknowledged it. Generating
and delivering are separate endpoints because the brief wants them to be separate buttons:
one produces bytes, the other asserts that somebody received them.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from api.deps import CurrentUser, pool
from api.services import exports as svc
from core.db import tenant_transaction

router = APIRouter(tags=["exports"])


@router.get("/exports")
async def list_exports(user: CurrentUser, run_id: str | None = None, limit: int = 100) -> dict[str, Any]:
    where = "WHERE e.run_id = %(run_id)s" if run_id else ""
    async with tenant_transaction(pool(), user.company_id) as cur:
        await cur.execute(f"""SELECT e.export_id::text AS id, e.run_id::text AS run_id, e.artifact_type,
                                     e.contract_version, e.report_version, e.generated_at, e.checksum,
                                     e.byte_size, e.destination, e.consumer, e.status, e.delivered_at,
                                     e.rejection_reason, r.target_month
                              FROM core.export_artifact e
                              JOIN meta.workflow_run r ON r.id = e.run_id
                              {where}
                              ORDER BY e.generated_at DESC LIMIT %(limit)s""",  # noqa: S608
                          {"run_id": run_id, "limit": min(limit, 500)})
        rows = [dict(r) for r in await cur.fetchall()]
    return {"total": len(rows), "rows": rows}


@router.get("/exports/{export_id}")
async def export_detail(export_id: str, user: CurrentUser) -> dict[str, Any]:
    async with tenant_transaction(pool(), user.company_id) as cur:
        await cur.execute("""SELECT e.export_id::text AS id, e.run_id::text AS run_id, e.artifact_type,
                                    e.contract_version, e.report_version, e.generated_at, e.checksum,
                                    e.byte_size, e.storage_key, e.destination, e.consumer, e.status,
                                    e.delivered_at, e.rejection_reason, r.target_month, r.as_of,
                                    r.agent_enabled, r.snapshot_id::text AS snapshot_id
                             FROM core.export_artifact e
                             JOIN meta.workflow_run r ON r.id = e.run_id
                             WHERE e.export_id = %s""", (export_id,))
        row = await cur.fetchone()
    if not row:
        raise HTTPException(404, "export not found")
    return dict(row)


class GenerateRequest(BaseModel):
    artifact_type: str = "plan_xlsx"
    report_version: int | None = None


@router.post("/runs/{run_id}/exports")
async def generate(run_id: str, body: GenerateRequest, user: CurrentUser) -> dict[str, Any]:
    """Generate an artifact from the run's frozen snapshot.

    A second request while one is in flight returns the running job rather than starting
    another — the caller gets the same export_id and can poll it.
    """
    if body.artifact_type not in svc.TYPES:
        raise HTTPException(400, f"unknown artifact type; expected one of {sorted(svc.TYPES)}")
    async with tenant_transaction(pool(), user.company_id) as cur:
        await cur.execute("SELECT id FROM meta.workflow_run WHERE id=%s", (run_id,))
        if not await cur.fetchone():
            raise HTTPException(404, "run not found")
        claimed = await svc.claim(cur, user.company_id, run_id, body.artifact_type,
                                  body.report_version, user.user_id)
    if not claimed["started"]:
        return {"export_id": claimed["id"], "status": "generating", "already_running": True}

    try:
        data = await _render(run_id, body.artifact_type, body.report_version, user)
    except Exception as exc:  # noqa: BLE001 - the slot must not stay held
        async with tenant_transaction(pool(), user.company_id) as cur:
            await svc.abandon(cur, claimed["id"], str(exc))
        raise HTTPException(500, "the export could not be generated") from None

    async with tenant_transaction(pool(), user.company_id) as cur:
        done = await svc.finish(cur, claimed["id"], data)
    return {"export_id": done["id"], "status": "generated", "checksum": done["checksum"],
            "byte_size": done["byte_size"], "contract_version": done["contract_version"],
            "already_running": False}


async def _render(run_id: str, artifact_type: str, report_version: int | None, user: CurrentUser) -> bytes:
    """Produce the bytes. Reads the run's own snapshot, so the result is reproducible."""
    from api.routers import runs as runs_router

    if artifact_type == "plan_xlsx":
        res = await runs_router.export_plan(run_id, user)
    elif artifact_type == "reasoning_xlsx":
        res = await runs_router.export_reasoning(run_id, user)
    else:
        res = await runs_router.export_reasoning_csv(run_id, user)
    body = res.body
    return bytes(body) if not isinstance(body, bytes) else body


class Delivery(BaseModel):
    destination: str
    consumer: str | None = None


@router.post("/exports/{export_id}/deliver")
async def deliver(export_id: str, body: Delivery, user: CurrentUser) -> dict[str, Any]:
    """Record that this artifact was sent somewhere.

    It does not send anything. There is no delivery worker in this build, by design: this
    marks what a person or another system did, so the log tells the truth about it.
    """
    async with tenant_transaction(pool(), user.company_id) as cur:
        await cur.execute("""UPDATE core.export_artifact
                             SET status='delivered', destination=%s, consumer=%s, delivered_at=now()
                             WHERE export_id=%s AND status IN ('generated', 'rejected')
                             RETURNING export_id::text AS id, status""",
                          (body.destination, body.consumer, export_id))
        row = await cur.fetchone()
    if not row:
        raise HTTPException(409, "that export is not in a state that can be marked delivered")
    return dict(row)


class Outcome(BaseModel):
    status: str
    reason: str | None = None


@router.post("/exports/{export_id}/outcome")
async def outcome(export_id: str, body: Outcome, user: CurrentUser) -> dict[str, Any]:
    """Record the consumer's answer: acknowledged, or rejected with a reason."""
    if body.status not in ("acknowledged", "rejected"):
        raise HTTPException(400, "status must be acknowledged or rejected")
    if body.status == "rejected" and not body.reason:
        raise HTTPException(400, "a rejection needs a reason")
    async with tenant_transaction(pool(), user.company_id) as cur:
        await cur.execute("""UPDATE core.export_artifact SET status=%s, rejection_reason=%s
                             WHERE export_id=%s AND status='delivered'
                             RETURNING export_id::text AS id, status""",
                          (body.status, body.reason, export_id))
        row = await cur.fetchone()
    if not row:
        raise HTTPException(409, "only a delivered export can be acknowledged or rejected")
    return dict(row)
