import re
from datetime import UTC, datetime
from secrets import token_urlsafe
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import httpx
from fastapi import APIRouter, Header, HTTPException, Request, Response

from .contracts import ChangeRoutine, CreateRoutine
from .db import execute, many, one
from .routines import enqueue_trigger, next_occurrence, verify_webhook
from .skills import SKILLS

router = APIRouter()
ROUTINE_COLUMNS = "id, bot_id, name, prompt, skill, trigger, cron, timezone, next_at, enabled"


@router.get("/skills")
async def skills():
    return [{"id": name, "label": label} for name, label in SKILLS.items()]


@router.get("/bots/{bot_id}/routines")
async def routines(bot_id: UUID, request: Request):
    async with request.app.state.store.engine.connect() as connection:
        return await many(connection, f"""
            SELECT {ROUTINE_COLUMNS}, (SELECT count(*) FROM routine_triggers t
                WHERE t.routine_id = routines.id AND t.run_id IS NULL) AS pending
            FROM routines WHERE bot_id = :bot ORDER BY created_at, id
        """, bot=bot_id)


@router.post("/bots/{bot_id}/routines", status_code=201)
async def add_routine(bot_id: UUID, body: CreateRoutine, request: Request, response: Response):
    try:
        ZoneInfo(body.timezone)
        if (body.trigger == "cron") != bool(body.cron):
            raise ValueError("Cron routines require a schedule.")
        if body.cron and any(re.search(r"[hr]\(", field, re.I) for field in body.cron.split()):
            raise ValueError("Only deterministic schedules are supported.")
        next_at = next_occurrence(body.cron, body.timezone, datetime.now(UTC)) if body.cron else None
    except (ValueError, ZoneInfoNotFoundError) as exc:
        raise HTTPException(422, "Use a valid five-field cron expression and IANA time zone.") from exc
    secret = token_urlsafe(32) if body.trigger == "webhook" else None
    async with request.app.state.store.engine.begin() as connection:
        bot = await one(connection, "SELECT id, team_role FROM bots WHERE id = :bot", bot=bot_id)
        if not bot:
            raise HTTPException(404, "Bot not found.")
        if body.skill and bot["team_role"] != "assistant":
            raise HTTPException(422, "Team bots use the tools for their assigned role.")
        routine = await one(connection, f"""
            INSERT INTO routines (id, bot_id, name, prompt, skill, trigger, cron, timezone, next_at, webhook_secret)
            VALUES (:id, :bot, :name, :prompt, :skill, :trigger, :cron, :timezone, :next_at, :secret)
            RETURNING {ROUTINE_COLUMNS}
        """, id=uuid4(), bot=bot_id, **body.model_dump(), next_at=next_at, secret=secret)
    if secret:
        response.headers["Cache-Control"] = "no-store"
        routine["webhook_secret"] = secret
    return routine


@router.patch("/bots/{bot_id}/routines/{routine_id}")
async def change_routine(bot_id: UUID, routine_id: UUID, body: ChangeRoutine, request: Request):
    async with request.app.state.store.engine.begin() as connection:
        routine = await one(connection, """
            SELECT enabled, cron, timezone, next_at FROM routines
            WHERE id = :id AND bot_id = :bot FOR UPDATE
        """, id=routine_id, bot=bot_id)
        if routine is None:
            raise HTTPException(404, "Routine not found.")
        next_at = routine["next_at"]
        if body.enabled and not routine["enabled"] and routine["cron"]:
            next_at = next_occurrence(routine["cron"], routine["timezone"], datetime.now(UTC))
        return await one(connection, f"""
            UPDATE routines SET enabled = :enabled, next_at = :next WHERE id = :id RETURNING {ROUTINE_COLUMNS}
        """, id=routine_id, enabled=body.enabled, next=next_at)


@router.post("/bots/{bot_id}/routines/{routine_id}/run", status_code=202)
async def run_routine(bot_id: UUID, routine_id: UUID, request: Request):
    async with request.app.state.store.engine.begin() as connection:
        routine = await one(connection, "SELECT enabled FROM routines WHERE bot_id = :bot AND id = :id FOR UPDATE",
                            bot=bot_id, id=routine_id)
        if routine is None:
            raise HTTPException(404, "Routine not found.")
        if not routine["enabled"]:
            raise HTTPException(409, "Enable this routine before running it.")
        return await enqueue_trigger(connection, routine_id, "manual", str(uuid4()))


@router.post("/webhooks/{routine_id}", status_code=202)
async def webhook(routine_id: UUID, request: Request,
                  x_biyoo_delivery: str = Header(default="", max_length=128),
                  x_biyoo_signature: str = Header(default="", max_length=71)):
    if not re.fullmatch(r"[a-zA-Z0-9_-]+", x_biyoo_delivery):
        raise HTTPException(422, "Provide a valid X-Biyoo-Delivery ID.")
    body = bytearray()
    async for chunk in request.stream():
        body.extend(chunk)
        if len(body) > 65_536:
            raise HTTPException(413, "The webhook body must be at most 64 KiB.")
    async with request.app.state.store.engine.begin() as connection:
        routine = await one(connection, """
            SELECT enabled, webhook_secret FROM routines WHERE id = :id AND trigger = 'webhook' FOR UPDATE
        """, id=routine_id)
        if routine is None:
            raise HTTPException(404, "Webhook not found.")
        if not verify_webhook(routine["webhook_secret"], x_biyoo_delivery, body, x_biyoo_signature):
            raise HTTPException(401, "Invalid webhook signature.")
        if not routine["enabled"]:
            raise HTTPException(409, "This routine is paused.")
        return await enqueue_trigger(connection, routine_id, "webhook", x_biyoo_delivery)


@router.get("/bots/{bot_id}/memory-tags")
async def memory_tags(bot_id: UUID, request: Request):
    async with request.app.state.store.engine.connect() as connection:
        return await many(connection, """
            SELECT source_tag, count(*) AS count FROM memories WHERE bot_id = :bot
            GROUP BY source_tag ORDER BY source_tag
        """, bot=bot_id)


@router.delete("/bots/{bot_id}/memory-tags/{tag}")
async def delete_tag(bot_id: UUID, tag: str, request: Request):
    async with request.app.state.store.engine.begin() as connection:
        removed = await execute(connection, "DELETE FROM memories WHERE bot_id = :bot AND source_tag = :tag",
                                bot=bot_id, tag=tag)
        return {"deleted": removed.rowcount}


ARTIFACT_SCOPE = """(a.bot_id = :bot OR EXISTS (
    SELECT FROM handoffs h JOIN runs parent ON parent.id = h.parent_run_id
    WHERE h.artifact_id = a.id AND parent.bot_id = :bot AND h.state = 'COMPLETED'
))"""


@router.get("/bots/{bot_id}/artifacts")
async def artifacts(bot_id: UUID, request: Request):
    async with request.app.state.store.engine.connect() as connection:
        return await many(connection, f"""
            SELECT a.id, a.filename, a.path, a.size_bytes, b.name AS author, t.created_at
            FROM artifacts a JOIN bots b ON b.id = a.bot_id
            JOIN tool_executions t ON t.id = a.id WHERE {ARTIFACT_SCOPE}
            ORDER BY t.created_at DESC, a.id DESC
        """, bot=bot_id)


@router.get("/bots/{bot_id}/artifacts/{artifact_id}")
async def artifact(bot_id: UUID, artifact_id: UUID, request: Request):
    async with request.app.state.store.engine.connect() as connection:
        saved = await one(connection, f"""
            SELECT a.path, a.filename FROM artifacts a WHERE a.id = :id AND {ARTIFACT_SCOPE}
        """, id=artifact_id, bot=bot_id)
    if saved is None:
        raise HTTPException(404, "Artifact not found.")
    try:
        settings = request.app.state.settings
        upstream = await request.app.state.client.post(settings.sandbox_url.rstrip("/") + "/files/read",
                                                       json={"path": saved["path"]}, timeout=10)
        if upstream.status_code == 404:
            raise HTTPException(404, "The artifact file is missing.")
        upstream.raise_for_status()
        content = upstream.json()["content"]
    except (httpx.HTTPError, KeyError, ValueError) as exc:
        raise HTTPException(502, "The workspace could not read this artifact.") from exc
    return Response(content, media_type="application/octet-stream", headers={
        "Content-Disposition": f'attachment; filename="{saved["filename"]}"', "Cache-Control": "no-store",
        "X-Content-Type-Options": "nosniff",
    })
