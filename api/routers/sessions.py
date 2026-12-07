"""Chat sessions, Ask messages (SSE) and suggested questions."""

from __future__ import annotations

import asyncio
from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from api.deps import CurrentUser, plan_config, pool, settings, store
from api.services.ask_agent import AskTurn
from api.services.plans import load_plan
from api.services.suggestions import candidate_facts, phrase
from api.services.workspace import open_workspace, snapshot_row
from api.sse import sse_response
from core.db import tenant_transaction
from core.llm import LLMClient
from core.sql import IMPORT_ROW

router = APIRouter(tags=["sessions"])


class NewSession(BaseModel):
    title: str | None = Field(default=None, max_length=200)


class NewMessage(BaseModel):
    content: str = Field(min_length=1, max_length=4000)


@router.post("/sessions")
async def create_session(body: NewSession, user: CurrentUser) -> dict[str, Any]:
    async with tenant_transaction(pool(), user.company_id) as cur:
        await cur.execute("INSERT INTO core.chat_session (company_id, title, created_by) VALUES (%s,%s,%s) "
                          "RETURNING id::text, title, created_at", (user.company_id, body.title, user.user_id))
        return dict(await cur.fetchone())


@router.get("/sessions")
async def list_sessions(user: CurrentUser) -> list[dict[str, Any]]:
    async with tenant_transaction(pool(), user.company_id) as cur:
        await cur.execute("SELECT id::text, title, created_at, current_run_id::text AS current_run_id "
                          "FROM core.chat_session ORDER BY created_at DESC LIMIT 50")
        return [dict(r) for r in await cur.fetchall()]


@router.get("/sessions/{session_id}")
async def get_session(session_id: str, user: CurrentUser) -> dict[str, Any]:
    async with tenant_transaction(pool(), user.company_id) as cur:
        await cur.execute("SELECT id::text, title, created_at, current_run_id::text AS current_run_id, "
                          "current_snapshot_id::text AS current_snapshot_id FROM core.chat_session WHERE id=%s",
                          (session_id,))
        s = await cur.fetchone()
        if not s:
            raise HTTPException(404, "chat not found")
        await cur.execute(f"""SELECT id::text, file_name, file_size, file_type, type_score, type_source, status,
                              rows_read, warnings, progress, error, created_at FROM ({IMPORT_ROW}) i
                              WHERE session_id=%s ORDER BY created_at""", (session_id,))
        datasets = [dict(r) for r in await cur.fetchall()]
        await cur.execute("SELECT id::text, role, content, evidence, tool_calls, created_at FROM core.chat_message "
                          "WHERE session_id=%s AND role <> 'tool' ORDER BY created_at", (session_id,))
        messages = [dict(r) for r in await cur.fetchall()]
        await cur.execute("SELECT id::text, status, target_month, created_at, dp_total FROM meta.workflow_run "
                          "WHERE session_id=%s ORDER BY created_at", (session_id,))
        runs = [dict(r) for r in await cur.fetchall()]
        # What the company has, not just this chat. The chat's own files stay in
        # "datasets" — Import and Map are about this conversation — but whether a question
        # can be asked depends on everything imported anywhere.
        await cur.execute(f"""SELECT count(*) FILTER (WHERE status = 'ready') AS ready,
                                     count(*) FILTER (WHERE status = 'mapped') AS storing,
                                     count(*) FILTER (WHERE status = 'ready'
                                                      AND file_type = 'erp_sales_orders') AS sales_ready,
                                     count(*) AS files
                              FROM ({IMPORT_ROW}) i""")
        company = dict(await cur.fetchone() or {})
    return {**dict(s), "datasets": datasets, "messages": messages, "runs": runs, "company_data": company}


@router.delete("/sessions/{session_id}")
async def delete_session(session_id: str, user: CurrentUser) -> dict[str, Any]:
    """Delete a chat with its files, mapping, runs, plans and messages (FK cascades). Stored
    uploads stay in the write-once bucket; the same file can be imported again afterwards."""
    async with tenant_transaction(pool(), user.company_id) as cur:
        await cur.execute("SELECT 1 FROM meta.job_queue WHERE session_id=%s AND status IN ('queued','running') "
                          "LIMIT 1", (session_id,))
        if await cur.fetchone():
            raise HTTPException(409, "A plan or file is still being processed in this chat. Stop the run or wait "
                                     "for it to finish, then delete the chat.")
        # import and materialize jobs have no run to cascade from
        await cur.execute("DELETE FROM meta.job_queue WHERE session_id=%s", (session_id,))
        await cur.execute("DELETE FROM core.chat_session WHERE id=%s RETURNING id", (session_id,))
        if not await cur.fetchone():
            raise HTTPException(404, "chat not found")
    return {"deleted": session_id}


@router.post("/sessions/{session_id}/messages")
async def post_message(session_id: str, body: NewMessage, user: CurrentUser):  # noqa: ANN201
    turn = AskTurn(pool(), store(), settings(), plan_config(), user.company_id, user.user_id, session_id)
    try:
        async with tenant_transaction(pool(), user.company_id) as cur:
            await cur.execute("SELECT 1 FROM core.chat_session WHERE id=%s", (session_id,))
            if not await cur.fetchone():
                raise HTTPException(404, "chat not found")
    except LookupError:
        raise HTTPException(404, "chat not found") from None
    return sse_response(turn.run(body.content))


@router.get("/sessions/{session_id}/suggestions")
async def suggestions(session_id: str, user: CurrentUser) -> dict[str, Any]:
    cfg = plan_config()
    async with tenant_transaction(pool(), user.company_id) as cur:
        snap = await snapshot_row(cur, session_id)
        await cur.execute("SELECT current_run_id::text AS r FROM core.chat_session WHERE id=%s", (session_id,))
        row = await cur.fetchone()
        lines = None
        if row and row["r"]:
            try:
                lines, _, _ = await load_plan(cur, row["r"])
            except LookupError:
                lines = None
    if snap is None:
        return {"plan": [], "why": [], "data": [], "has_data": False}
    ws = await open_workspace(snap, store(), user.company_id, lines, settings().tmp_dir,
                              settings().duckdb_memory_limit)
    try:
        facts = candidate_facts(ws.con, lines is not None, cfg.get("suggest.move_pct"), cfg.get("suggest.osa_alert"),
                                cfg.get("fill.threshold"))
    finally:
        ws.con.close()
    s = settings()
    llm = LLMClient(api_key=s.openrouter_api_key.get_secret_value(), model=s.llm_model,
                    base_url=s.openrouter_base_url, timeout_s=20)
    out = await asyncio.to_thread(phrase, llm, facts, lines is not None, int(cfg.get("suggest.max_questions")),
                                  session_id, user.company_id)
    return {**out, "has_data": True, "workspace": ws.summary}
