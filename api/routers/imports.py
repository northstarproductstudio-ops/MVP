"""Import (MVP-01), proposed mapping (MVP-04), saved mapping (MVP-09) and file-type fixes."""

from __future__ import annotations

import hashlib
from collections import defaultdict
from typing import Any

from fastapi import APIRouter, File, HTTPException, UploadFile
from psycopg.types.json import Jsonb
from pydantic import BaseModel

from api.deps import CurrentUser, pool, store
from api.services.wake import wake_worker
from core.db import tenant_transaction
from core.domain.adapters import REGISTRY
from core.domain.variables import catalogue, categories
from core.models.imports import MappingSave
from core.plan_config import PlanConfig
from core.sql import EXCLUDED_IMPORTS, IMPORT_ROW
from core.storage import upload_key

router = APIRouter(tags=["imports"])
# Files per upload, and the ceiling on what one workspace keeps.
MAX_FILES = 10
MAX_COMPANY_FILES = 100
ALLOWED = (".csv", ".xlsx", ".xlsm", ".xls")
CHUNK = 1024 * 1024


@router.post("/imports")
async def upload(user: CurrentUser, files: list[UploadFile] = File(...)) -> dict[str, Any]:
    """Import data into the workspace. There is no per-chat import: data is the company's."""
    session_id: str | None = None
    if not 1 <= len(files) <= MAX_FILES:
        raise HTTPException(400, f"Add between 1 and {MAX_FILES} files")
    async with tenant_transaction(pool(), user.company_id) as cur:
        await cur.execute("SELECT count(*) AS n FROM raw.import_event "
                          "WHERE status NOT IN ('failed','duplicate')")
        if (await cur.fetchone())["n"] + len(files) > MAX_COMPANY_FILES:
            raise HTTPException(400, f"The workspace holds at most {MAX_COMPANY_FILES} files")
    out = []
    for f in files:
        name = f.filename or "upload"
        if not name.lower().endswith(ALLOWED):
            out.append({"file_name": name, "status": "failed", "error": "Only CSV and XLSX files are supported"})
            continue
        # hash first (streamed from the spooled upload), then stream to Storage
        h = hashlib.sha256()
        size = 0
        while chunk := await f.read(CHUNK):
            h.update(chunk)
            size += len(chunk)
        sha = h.hexdigest()
        async with tenant_transaction(pool(), user.company_id) as cur:
            await cur.execute(
                """SELECT e.import_id::text AS id, f.original_filename AS file_name
                   FROM raw.inbox_file f JOIN raw.import_event e ON e.inbox_file_id = f.inbox_file_id
                   WHERE f.content_sha256=%s AND e.status NOT IN ('failed','duplicate')
                   ORDER BY e.started_at DESC LIMIT 1""", (sha,))
            dup = await cur.fetchone()
        if dup:
            # Same bytes: hand back the import that already covers them. No second event,
            # no rows written. Identity is the content hash, never the filename.
            out.append({"file_name": name, "status": "duplicate", "import_id": dup["id"],
                        "error": f"Same content as {dup['file_name']}; returning that import"})
            continue
        key = upload_key(user.company_id, session_id or "workspace", sha, name)
        await f.seek(0)

        def chunks(fh=f.file):  # sync generator over the spooled temp file
            while True:
                b = fh.read(CHUNK)
                if not b:
                    return
                yield b

        import asyncio

        try:
            await asyncio.to_thread(store().put_stream, key, chunks())
        except Exception as exc:  # noqa: BLE001
            if "write-once" not in str(exc):
                raise HTTPException(502, "Could not store the file; please retry") from None
        async with tenant_transaction(pool(), user.company_id) as cur:
            await cur.execute(
                """INSERT INTO raw.inbox_file (company_id, content_sha256, byte_size, original_filename, storage_key)
                   VALUES (%s,%s,%s,%s,%s)
                   ON CONFLICT (company_id, content_sha256) DO UPDATE SET original_filename = excluded.original_filename
                   RETURNING inbox_file_id::text""", (user.company_id, sha, size, name, key))
            fid = (await cur.fetchone())["inbox_file_id"]
            # mode is 'replace' when this file has been imported before (its earlier import
            # failed or was itself a duplicate), 'append' the first time.
            await cur.execute(
                """INSERT INTO raw.import_event (company_id, inbox_file_id, session_id, mode)
                   SELECT %s, %s, %s::uuid, CASE WHEN EXISTS (SELECT 1 FROM raw.import_event p
                                                              WHERE p.inbox_file_id = %s)
                                                 THEN 'replace' ELSE 'append' END
                   RETURNING import_id::text""", (user.company_id, fid, session_id, fid))
            did = (await cur.fetchone())["import_id"]
            # meta.job_queue.session_id is the chat lock the worker serialises on, not
            # ownership: no import job ever reads it. An import with no chat borrows the
            # company's oldest, and a workspace with no chat at all locks on the company
            # itself -- there is nothing to borrow, and falling through to NULL made the
            # very first import into a new workspace fail on a not-null constraint.
            await cur.execute(
                """INSERT INTO meta.job_queue (company_id, session_id, import_id, kind)
                   SELECT %s, coalesce(%s::uuid, (SELECT id FROM core.chat_session
                                                  WHERE company_id = meta.current_company()
                                                  ORDER BY created_at LIMIT 1), %s::uuid), %s, 'import'""",
                (user.company_id, session_id, user.company_id, did))
        out.append({"file_name": name, "status": "uploaded", "import_id": did, "size": size})
    wake_worker()
    return {"files": out}


@router.get("/imports")
async def list_imports(user: CurrentUser, include_hidden: bool = False) -> list[dict[str, Any]]:
    """Every import this company has ever attempted, newest first.

    An import belongs to the company, not to a chat, so a file uploaded from Import data
    has no session and appears in no chat's datasets. The mapping screen and the import
    history both read this; the history wants the failed attempts too, so nothing is
    filtered out here.
    """
    async with tenant_transaction(pool(), user.company_id) as cur:
        await cur.execute(f"""SELECT id::text, file_name, file_size, status, file_type, module, mode,
                              rows_read, rows_written, rows_rejected, error, created_at, finished_at,
                              session_id::text AS session_id,
                              proposal IS NOT NULL AS has_proposal,
                              id::text = ANY ({EXCLUDED_IMPORTS}) AS hidden
                              FROM ({IMPORT_ROW}) i
                              WHERE %s OR id::text <> ALL ({EXCLUDED_IMPORTS})
                              ORDER BY created_at DESC""", (include_hidden,))
        rows = [dict(r) for r in await cur.fetchall()]
    for d in rows:
        d["type_name"] = REGISTRY[d["file_type"]].name if d["file_type"] in REGISTRY else d["file_type"]
    return rows


@router.get("/mapping/fields")
async def mapping_fields(user: CurrentUser) -> dict[str, Any]:
    """Every readable file's proposed mapping, and the variable catalogue, in one answer.

    The mapping screen shows all files at once. Asking per file costs one round trip per
    file, which is what made that screen arrive in pieces, so it asks for all of it here.
    """
    async with tenant_transaction(pool(), user.company_id) as cur:
        await cur.execute(f"""SELECT id::text, file_name, status, file_type, rows_read, proposal
                              FROM ({IMPORT_ROW}) i
                              WHERE proposal IS NOT NULL
                                AND status IN ('parsed','mapped','ready')
                                AND id::text <> ALL ({EXCLUDED_IMPORTS})
                              ORDER BY created_at DESC""")
        files = [dict(r) for r in await cur.fetchall()]
        await cur.execute("SELECT name, category, data_type, tier, level FROM core.variable "
                          "ORDER BY tier, category, name")
        company_vars = [dict(r) for r in await cur.fetchall()]
    vars_ = {v.name: {"name": v.name, "category": v.category, "data_type": v.data_type,
                      "tier": v.tier, "level": v.level} for v in catalogue().values()}
    for v in company_vars:
        vars_.setdefault(v["name"], v)
    return {"files": files, "variables": list(vars_.values()),
            "categories": sorted(set(categories()) | {v["category"] for v in company_vars})}


class Hidden(BaseModel):
    hidden: bool


@router.put("/imports/{import_id}/hidden")
async def set_hidden(import_id: str, body: Hidden, user: CurrentUser) -> dict[str, Any]:
    """Hide an import from the app without deleting anything.

    A hidden import keeps every row it wrote and stays in the history; plans, chat and
    mapping simply stop counting it. The set is a company config version, so this is
    reversible and leaves a trail of who changed it.
    """
    async with tenant_transaction(pool(), user.company_id) as cur:
        await cur.execute("SELECT 1 FROM raw.import_event WHERE import_id=%s", (import_id,))
        if not await cur.fetchone():
            raise HTTPException(404, "file not found")
        await cur.execute("""SELECT id::text, config FROM meta.config_version
                             WHERE company_id = %s OR company_id IS NULL
                             ORDER BY (company_id IS NULL), created_at DESC LIMIT 1""", (user.company_id,))
        row = await cur.fetchone()
        if not row:
            raise HTTPException(409, "No business configuration has been seeded")
        cfg = dict(row["config"] or {})
        current = list((cfg.get("imports") or {}).get("excluded") or [])
        after = sorted(set(current) | {import_id}) if body.hidden else [x for x in current if x != import_id]
        if after == current:
            return {"import_id": import_id, "hidden": body.hidden}
        cfg["imports"] = {**(cfg.get("imports") or {}), "excluded": after}
        new_cfg = PlanConfig(cfg)
        await cur.execute(
            """INSERT INTO meta.config_version (company_id, parent_id, config, sha256, created_by, note)
               VALUES (%s,%s,%s,%s,%s,%s)""",
            (user.company_id, row["id"], Jsonb(new_cfg.as_dict()), new_cfg.sha256, user.user_id,
             f"{'hid' if body.hidden else 'unhid'} an import (Import data)"))
    return {"import_id": import_id, "hidden": body.hidden}


@router.get("/imports/{import_id}")
async def import_progress(import_id: str, user: CurrentUser) -> dict[str, Any]:
    async with tenant_transaction(pool(), user.company_id) as cur:
        await cur.execute(f"""SELECT id::text, file_name, file_size, status, file_type, type_score, type_source,
                              rows_read, rows_written, rows_rejected, module, mode, warnings, progress, error,
                              created_at, finished_at, session_id::text AS session_id,
                              proposal IS NOT NULL AS has_proposal
                              FROM ({IMPORT_ROW}) i WHERE id=%s""", (import_id,))
        d = await cur.fetchone()
    if not d:
        raise HTTPException(404, "file not found")
    d = dict(d)
    d["type_name"] = REGISTRY[d["file_type"]].name if d["file_type"] in REGISTRY else d["file_type"]
    return d


@router.get("/imports/{import_id}/mapping")
async def get_mapping(import_id: str, user: CurrentUser) -> dict[str, Any]:
    async with tenant_transaction(pool(), user.company_id) as cur:
        await cur.execute(f"SELECT id::text, file_name, status, file_type, proposal, rows_read "
                          f"FROM ({IMPORT_ROW}) i WHERE id=%s", (import_id,))
        d = await cur.fetchone()
        await cur.execute("SELECT name, category, data_type, tier, level FROM core.variable ORDER BY tier, category, name")
        company_vars = [dict(r) for r in await cur.fetchall()]
    if not d:
        raise HTTPException(404, "file not found")
    if not d["proposal"]:
        raise HTTPException(409, "The file is still being read")
    vars_ = {v.name: {"name": v.name, "category": v.category, "data_type": v.data_type, "tier": v.tier,
                      "level": v.level} for v in catalogue().values()}
    for v in company_vars:
        vars_.setdefault(v["name"], v)
    return {"import_id": d["id"], "file_name": d["file_name"], "status": d["status"], "rows_read": d["rows_read"],
            "proposal": d["proposal"], "variables": list(vars_.values()),
            "categories": sorted(set(categories()) | {v["category"] for v in company_vars}),
            "file_types": [{"key": k, "name": a.name} for k, a in REGISTRY.items()]}


class TypeFix(BaseModel):
    file_type: str
    custom_name: str | None = None


@router.patch("/imports/{import_id}/type")
async def set_type(import_id: str, body: TypeFix, user: CurrentUser) -> dict[str, Any]:
    if body.file_type not in REGISTRY:
        raise HTTPException(400, "unknown file type")
    async with tenant_transaction(pool(), user.company_id) as cur:
        await cur.execute("""UPDATE raw.inbox_file SET detected_template=%s, detection_source='user'
                             WHERE inbox_file_id = (SELECT inbox_file_id FROM raw.import_event WHERE import_id=%s)""",
                          (body.file_type, import_id))
        await cur.execute("UPDATE raw.import_event SET template=%s, status='uploaded', proposal=NULL "
                          "WHERE import_id=%s RETURNING session_id::text", (body.file_type, import_id))
        r = await cur.fetchone()
        if not r:
            raise HTTPException(404, "file not found")
        if body.file_type == "custom" and body.custom_name:
            await cur.execute("INSERT INTO core.file_type (company_id, key, name, is_custom) VALUES (%s,%s,%s,true) "
                              "ON CONFLICT DO NOTHING", (user.company_id, f"custom:{body.custom_name}",
                                                          body.custom_name))
        await cur.execute(
            """INSERT INTO meta.job_queue (company_id, session_id, import_id, kind)
               SELECT %s, coalesce(%s::uuid, (SELECT id FROM core.chat_session
                                                  WHERE company_id = meta.current_company()
                                                  ORDER BY created_at LIMIT 1), %s::uuid), %s, 'import'""", (user.company_id, r["session_id"], user.company_id, import_id))
    wake_worker()
    return {"import_id": import_id, "file_type": body.file_type, "status": "uploaded"}


@router.put("/imports/{import_id}/mapping")
async def save_mapping(import_id: str, body: MappingSave, user: CurrentUser) -> dict[str, Any]:
    cat = catalogue()
    async with tenant_transaction(pool(), user.company_id) as cur:
        await cur.execute("SELECT import_id::text AS id, session_id::text, template AS file_type, proposal, "
                          "warnings FROM raw.import_event WHERE import_id=%s FOR UPDATE", (import_id,))
        d = await cur.fetchone()
        if not d or not d["proposal"]:
            raise HTTPException(409, "No proposed mapping to save")
        proposal = {(f["sheet"], f["source_field"]): f for f in d["proposal"]["fields"]}
        used: dict[tuple[str, str], str] = {}
        for f in body.fields:
            if f.variable and f.variable in cat and cat[f.variable].tier == 1 and f.state != "not_stored":
                k = (f.sheet, f.variable)
                if k in used:
                    raise HTTPException(400, f"Two fields map to {f.variable}: {used[k]} and {f.source_field}")
                used[k] = f.source_field
        await cur.execute("SELECT coalesce(max(version), 0) + 1 AS v FROM core.field_mapping_version WHERE file_type=%s",
                          (d["file_type"],))
        version = (await cur.fetchone())["v"]
        await cur.execute("INSERT INTO core.field_mapping_version (company_id, file_type, version, created_by, note) "
                          "VALUES (%s,%s,%s,%s,%s) RETURNING id::text",
                          (user.company_id, d["file_type"], version, user.user_id, body.note))
        vid = (await cur.fetchone())["id"]
        stored, not_stored, custom, new_cats = [], [], 0, set()
        known_cats = set(categories())
        for f in body.fields:
            prop = proposal.get((f.sheet, f.source_field), {})
            if f.state == "needs_decision":
                raise HTTPException(400, f"{f.source_field} still needs a decision")
            if f.variable and f.state != "not_stored":
                state = "custom" if f.state == "custom" else "confirmed"
                custom += state == "custom"
                if f.variable not in cat:
                    category = f.category or (f.new_variable.category if f.new_variable else "Other")
                    await cur.execute(
                        """INSERT INTO core.variable (company_id, name, category, data_type, tier, level, origin)
                           VALUES (%s,%s,%s,%s,2,'none',%s) ON CONFLICT DO NOTHING""",
                        (user.company_id, f.variable, category,
                         (f.new_variable.data_type if f.new_variable else prop.get("inferred_type")) or "text",
                         "user" if f.state == "custom" else "agent"))
                    if category not in known_cats:
                        new_cats.add(category)
                stored.append((f, state))
            else:
                not_stored.append(f.source_field)
            await cur.execute(
                """INSERT INTO core.field_mapping (company_id, version_id, source_sheet, source_field, variable, category,
                   state, confidence, sample_values) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                (user.company_id, vid, f.sheet, f.source_field, f.variable if f.state != "not_stored" else None,
                 f.category, "not_stored" if f.state == "not_stored" or not f.variable else
                 ("custom" if f.state == "custom" else "confirmed"), prop.get("confidence"),
                 Jsonb(prop.get("sample_values") or [])))
        await cur.execute("UPDATE raw.import_event SET status='mapped', mapping_version_id=%s WHERE import_id=%s",
                          (vid, import_id))
        await cur.execute(
            """INSERT INTO meta.job_queue (company_id, session_id, import_id, kind)
               SELECT %s, coalesce(%s::uuid, (SELECT id FROM core.chat_session
                                                  WHERE company_id = meta.current_company()
                                                  ORDER BY created_at LIMIT 1), %s::uuid), %s, 'materialize'""", (user.company_id, d["session_id"], user.company_id, import_id))
        await cur.execute("SELECT match_method, count(*) AS n FROM core.sku_crosswalk GROUP BY 1")
        cw = {r["match_method"]: r["n"] for r in await cur.fetchall()}
    wake_worker()
    by_cat: dict[str, list[str]] = defaultdict(list)
    for f, _ in stored:
        c = cat[f.variable].category if f.variable in cat else (f.category or "Other")
        by_cat[c].append(f.variable)
    return {"import_id": import_id, "mapping_version": version, "variables_stored": len(stored),
            "categories": len(by_cat), "new_categories": sorted(new_cats), "custom_mappings": custom,
            "fields_not_stored": not_stored,
            "available": [{"category": k, "variables": sorted(set(v))} for k, v in sorted(by_cat.items())],
            "warnings": d["warnings"] or [], "crosswalk": cw}
