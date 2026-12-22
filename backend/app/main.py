import asyncio
import json
from contextlib import asynccontextmanager, suppress
from time import monotonic
from typing import Literal
from uuid import UUID, uuid4

import httpx
from fastapi import APIRouter, FastAPI, HTTPException, Query, Request
from fastapi.responses import JSONResponse, StreamingResponse
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool

from .browser_approvals import repeat_scope
from .chat_history import delete_chat
from .config import Settings
from .contracts import ChangeModel, ComputerLease, CreateBot, CreateTeam, ResolveApproval, SendMessage, StartWorkspace
from .db import Store, bot_status, event, execute, many, one
from .handoffs import parent_context
from .mcp_gateway import discover
from .phase4_api import router as phase4
from .providers import Providers, provider_options
from .routines import active_run, create_run, lock_bot
from .runtime import Runtime
from .tools import Sandbox, apply_edits
from .workspace_cleanup import router as workspace_cleanup


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = Settings()
    store = Store(settings)
    try:
        async with AsyncConnectionPool(
            conninfo=settings.checkpoint_dsn, open=False, min_size=1, max_size=5,
            kwargs={"autocommit": True, "row_factory": dict_row, "prepare_threshold": 0},
        ) as pool, httpx.AsyncClient(timeout=httpx.Timeout(70, connect=5), trust_env=False) as client:
            saver = AsyncPostgresSaver(pool)
            await saver.setup()
            await discover()
            runtime = Runtime(store, saver, Providers(client, settings), Sandbox(client, settings.sandbox_url))
            worker = asyncio.create_task(runtime.work())
            app.state.store = store
            app.state.settings = settings
            app.state.worker = worker
            app.state.client = client
            try:
                yield
            finally:
                worker.cancel()
                with suppress(asyncio.CancelledError):
                    await worker
    finally:
        await store.engine.dispose()


app = FastAPI(title="Biyoo Control Plane", version="0.5.0", lifespan=lifespan)
api = APIRouter(prefix="/api/v1")


def require_row(row, description: str):
    if row is None:
        raise HTTPException(404, f"{description} not found.")
    return row


@app.get("/health")
async def health(request: Request):
    if request.app.state.worker.done():
        raise HTTPException(503, "The run worker is unavailable.")
    async with request.app.state.store.engine.connect() as connection:
        await execute(connection, "SELECT 1")
    return {"status": "ok"}


@api.get("/bots")
async def bots(request: Request):
    async with request.app.state.store.engine.connect() as connection:
        return await many(connection, "SELECT * FROM bots ORDER BY is_main DESC, created_at, id")


@api.get("/models")
async def models(request: Request):
    return [{"id": provider, "label": label, "model": model, "configured": configured}
            for provider, (label, model, configured) in provider_options(request.app.state.settings).items()]


def select_model(settings, provider, requested):
    label, default, configured = provider_options(settings)[provider]
    model = default if provider == "demo" else requested or default
    if not configured or not model:
        raise HTTPException(422, f"Configure {label} on the control service and choose a model.")
    return model


@api.post("/workspace/start", status_code=201)
async def start_workspace(body: StartWorkspace, request: Request):
    model = select_model(request.app.state.settings, body.model_provider, body.model_name)
    introduction = f"The workspace owner goes by {body.display_name}."
    if body.focus:
        introduction += f" They said this about what they want help with:\n{body.focus}"
    async with request.app.state.store.engine.begin() as connection:
        bot = await one(connection, """
            INSERT INTO bots (id, name, role, system_prompt, model_provider, model_name, is_main)
            VALUES (:id, 'Biyoo', 'Main bot', :intro, :provider, :model, true)
            ON CONFLICT (is_main) WHERE is_main DO NOTHING RETURNING *
        """, id=uuid4(), intro=introduction, provider=body.model_provider, model=model)
        return bot or require_row(await one(connection, "SELECT * FROM bots WHERE is_main"), "Main bot")


@api.post("/bots", status_code=201)
async def create_bot(body: CreateBot, request: Request):
    model = select_model(request.app.state.settings, body.model_provider, body.model_name)
    async with request.app.state.store.engine.begin() as connection:
        return await one(connection, """
            INSERT INTO bots (id, name, role, system_prompt, model_provider, model_name)
            VALUES (:id, :name, :role, :system_prompt, :provider, :model) RETURNING *
        """, id=uuid4(), name=body.name, role=body.role, system_prompt=body.system_prompt,
            provider=body.model_provider, model=model)


@api.patch("/bots/{bot_id}/model")
async def change_model(bot_id: UUID, body: ChangeModel, request: Request):
    model = select_model(request.app.state.settings, body.model_provider, body.model_name)
    async with request.app.state.store.engine.begin() as connection:
        require_row(await lock_bot(connection, bot_id), "Bot")
        if await active_run(connection, bot_id):
            raise HTTPException(409, "Wait for the current run before changing this bot's model.")
        return await one(connection, """
            UPDATE bots SET model_provider = :provider, model_name = :model WHERE id = :id RETURNING *
        """, provider=body.model_provider, model=model, id=bot_id)


@api.post("/teams", status_code=201)
async def create_team(body: CreateTeam, request: Request):
    model = select_model(request.app.state.settings, body.model_provider, body.model_name)
    roles = (
        ("researcher", "Researcher", "Collect verified facts from the workspace or a requested source. Save research notes as an artifact."),
        ("writer", "Writer", "Read the assigned research handoff, then write a report using that evidence. Save your result as an artifact."),
        ("coordinator", "Coordinator", "Delegate evidence gathering to the researcher, pass the completed handoff ID to the writer, and present the final report."),
    )
    team = {}
    async with request.app.state.store.engine.begin() as connection:
        for team_role, label, prompt in roles:
            team[team_role] = await one(connection, """
                INSERT INTO bots (id, name, role, system_prompt, model_provider, model_name, team_role, researcher_id, writer_id)
                VALUES (:id, :name, :role, :prompt, :provider, :model, :team_role, :researcher, :writer) RETURNING *
            """, id=uuid4(), name=f"{body.name} · {label}", role=label, prompt=prompt, provider=body.model_provider,
                model=model, team_role=team_role,
                researcher=team["researcher"]["id"] if team_role == "coordinator" else None,
                writer=team["writer"]["id"] if team_role == "coordinator" else None)
    return team


@api.patch("/teams/{coordinator_id}/model")
async def change_team_model(coordinator_id: UUID, body: ChangeModel, request: Request):
    model = select_model(request.app.state.settings, body.model_provider, body.model_name)
    async with request.app.state.store.engine.begin() as connection:
        coordinator = require_row(await one(connection, """
            SELECT researcher_id, writer_id FROM bots WHERE id = :id AND team_role = 'coordinator'
        """, id=coordinator_id), "Team")
        ids = [coordinator_id, coordinator["researcher_id"], coordinator["writer_id"]]
        members = await many(connection, "SELECT id FROM bots WHERE id = ANY(:ids) ORDER BY id FOR UPDATE", ids=ids)
        if len(members) != 3:
            raise HTTPException(409, "This team is missing a specialist.")
        for member in members:
            if await active_run(connection, member["id"]):
                raise HTTPException(409, "Wait for the team's current work before changing its model.")
        return await many(connection, """
            UPDATE bots SET model_provider = :provider, model_name = :model
            WHERE id = ANY(:ids) RETURNING *
        """, provider=body.model_provider, model=model, ids=ids)

@api.get("/teams/{coordinator_id}/work")
async def team_work(coordinator_id: UUID, request: Request):
    async with request.app.state.store.engine.connect() as connection:
        require_row(await one(connection, """
            SELECT id FROM bots WHERE id = :id AND (team_role = 'coordinator' OR is_main)
        """, id=coordinator_id), "Team")
        return await many(connection, """
            SELECT h.id, h.task, h.state, h.summary, h.artifact_id, h.created_at,
                   member.id AS specialist_id, member.name AS specialist_name, a.id AS approval_id,
                   artifact.filename
            FROM handoffs h
            JOIN runs parent ON parent.id = h.parent_run_id
            JOIN bots member ON member.id = h.specialist_id
            LEFT JOIN runs child ON child.id = h.child_run_id
            LEFT JOIN approval_requests a ON a.id = child.approval_id AND a.status = 'PENDING'
            LEFT JOIN artifacts artifact ON artifact.id = h.artifact_id
            WHERE parent.bot_id = :id AND parent.chat_deleted_at IS NULL
            ORDER BY (a.id IS NOT NULL) DESC, h.created_at DESC, h.id LIMIT 50
        """, id=coordinator_id)


@api.get("/bots/{bot_id}/messages")
async def messages(bot_id: UUID, request: Request, limit: int = Query(50, ge=1, le=200)):
    async with request.app.state.store.engine.connect() as connection:
        require_row(await one(connection, "SELECT id FROM bots WHERE id = :id", id=bot_id), "Bot")
        rows = await many(connection, "SELECT * FROM messages WHERE bot_id = :bot ORDER BY id DESC LIMIT :limit",
                          bot=bot_id, limit=limit)
        return list(reversed(rows))


@api.delete("/bots/{bot_id}/messages")
async def remove_chat(bot_id: UUID, request: Request):
    async with request.app.state.store.engine.begin() as connection:
        require_row(await lock_bot(connection, bot_id), "Bot")
        if await active_run(connection, bot_id):
            raise HTTPException(409, "Finish the current run or resolve its approval before deleting this chat.")
        return await delete_chat(connection, bot_id)


async def desktop_request(request: Request, operation: str, payload: dict):
    url = request.app.state.settings.sandbox_url.rstrip("/")
    try:
        response = await request.app.state.client.post(f"{url}/desktop/{operation}", json=payload, timeout=20)
        return JSONResponse(response.json(), status_code=response.status_code)
    except (httpx.RequestError, ValueError) as exc:
        raise HTTPException(502, "The shared computer is unavailable.") from exc


@api.post("/bots/{bot_id}/computer/takeover")
async def take_computer(bot_id: UUID, request: Request):
    async with request.app.state.store.engine.connect() as connection:
        require_row(await one(connection, "SELECT id FROM bots WHERE id = :id", id=bot_id), "Bot")
    return await desktop_request(request, "takeover", {"bot_id": str(bot_id)})


@api.post("/bots/{bot_id}/computer/{operation}")
async def computer_lease(bot_id: UUID, operation: Literal["renew", "release"], body: ComputerLease, request: Request):
    return await desktop_request(request, operation, {"bot_id": str(bot_id), "token": str(body.token)})


@api.post("/bots/{bot_id}/computer/apps/{app}")
async def open_computer_app(bot_id: UUID, app: Literal["browser", "files", "terminal"], body: ComputerLease, request: Request):
    return await desktop_request(request, f"apps/{app}", {"bot_id": str(bot_id), "token": str(body.token)})


@api.post("/bots/{bot_id}/messages", status_code=202)
async def send_message(bot_id: UUID, body: SendMessage, request: Request):
    async with request.app.state.store.engine.begin() as connection:
        bot = require_row(await lock_bot(connection, bot_id), "Bot")
        if body.skill and bot["team_role"] != "assistant":
            raise HTTPException(422, "Team bots use the tools for their assigned role.")
        if body.assignee and bot["team_role"] != "coordinator":
            raise HTTPException(422, "Choose a team coordinator to assign work to a specialist.")
        if body.assignee:
            member = require_row(await one(connection, """
                SELECT member.model_provider
                FROM bots team JOIN bots member ON member.id =
                    CASE WHEN :role = 'researcher' THEN team.researcher_id ELSE team.writer_id END
                WHERE team.id = :id
            """, role=body.assignee, id=bot_id), "Specialist")
            if member["model_provider"] == "demo":
                raise HTTPException(422, "Choose a model-backed specialist for a direct assignment.")
        active = await active_run(connection, bot_id)
        if active:
            raise HTTPException(409, detail={"message": "This bot has an active run.", "run_id": str(active["id"])})
        run_id = await create_run(connection, bot_id, body.content, skill=body.skill, assignee=body.assignee)
    return {"run_id": run_id, "status": "QUEUED"}


@api.get("/runs/{run_id}")
async def run_status(run_id: UUID, request: Request):
    async with request.app.state.store.engine.connect() as connection:
        return require_row(await one(connection, "SELECT * FROM runs WHERE id = :id AND chat_deleted_at IS NULL", id=run_id), "Run")


@api.get("/runs/{run_id}/tools")
async def run_tools(run_id: UUID, request: Request):
    async with request.app.state.store.engine.connect() as connection:
        require_row(await one(connection, "SELECT id FROM runs WHERE id = :id AND chat_deleted_at IS NULL", id=run_id), "Run")
        return {"tools": await many(connection, "SELECT * FROM tool_executions WHERE run_id = :id ORDER BY created_at, id", id=run_id)}


@api.get("/runs/{run_id}/handoffs")
async def run_handoffs(run_id: UUID, request: Request):
    async with request.app.state.store.engine.connect() as connection:
        require_row(await one(connection, "SELECT id FROM runs WHERE id = :id AND chat_deleted_at IS NULL", id=run_id), "Run")
        return await many(connection, """
            SELECT h.*, b.name AS specialist_name, a.filename, a.path
            FROM handoffs h JOIN bots b ON b.id = h.specialist_id LEFT JOIN artifacts a ON a.id = h.artifact_id
            WHERE h.parent_run_id = :run ORDER BY h.created_at, h.id
        """, run=run_id)


@api.get("/approvals/{approval_id}")
async def approval_request(approval_id: UUID, request: Request):
    async with request.app.state.store.engine.connect() as connection:
        return require_row(await one(connection, "SELECT * FROM approval_requests WHERE id = :id", id=approval_id), "Approval")


@api.post("/approvals/{approval_id}/resolve", status_code=202)
async def resolve(approval_id: UUID, body: ResolveApproval, request: Request):
    async with request.app.state.store.engine.begin() as connection:
        approval = require_row(await one(connection, "SELECT * FROM approval_requests WHERE id = :id FOR UPDATE",
                                         id=approval_id), "Approval")
        if approval["status"] != "PENDING":
            raise HTTPException(409, "This approval already has a decision.")
        if body.decision == "REJECTED" and body.modified_args is not None:
            raise HTTPException(422, "Edits require an approval.")
        if body.repeat_for_run and (body.decision != "APPROVED"
                                    or repeat_scope(approval["tool_name"], approval["proposed_args"]) is None):
            raise HTTPException(422, "Repeat approval is available for an exact browser form submission.")
        if body.modified_args is not None:
            try:
                apply_edits(approval["tool_name"], approval["proposed_args"], body.modified_args)
            except ValueError as exc:
                raise HTTPException(422, "The edited arguments do not match the permitted fields and values.") from exc

        run = await one(connection, """
            UPDATE runs SET status = 'QUEUED' WHERE id = :run AND status = 'WAITING_APPROVAL' AND approval_id = :id
            RETURNING bot_id
        """, run=approval["run_id"], id=approval_id)
        if run is None:
            raise HTTPException(409, "The run is no longer waiting for this approval.")
        await execute(connection, """
            UPDATE approval_requests SET status = :status, modified_args = CAST(:args AS jsonb),
            note = :note, repeat_for_run = :repeat, resolved_at = now() WHERE id = :id
        """, status=body.decision, args=json.dumps(body.modified_args) if body.modified_args is not None else None,
            note=body.note, repeat=body.repeat_for_run, id=approval_id)
        await event(connection, run["bot_id"], approval["run_id"], "approval_resolved",
                    approval_id=str(approval_id), decision=body.decision, modified_args=body.modified_args,
                    note=body.note, repeat_for_run=body.repeat_for_run)
        if handoff := await parent_context(connection, approval["run_id"]):
            await event(connection, handoff["parent_bot_id"], handoff["parent_run_id"], "approval_resolved",
                        approval_id=str(approval_id), decision=body.decision, repeat_for_run=body.repeat_for_run)
        await bot_status(connection, run["bot_id"], approval["run_id"], "THINKING")
    return {"approval_id": approval_id, "run_id": approval["run_id"], "decision": body.decision}


@api.get("/bots/{bot_id}/stream")
async def stream(bot_id: UUID, request: Request, after: int = Query(0, ge=0, lt=2**63)):
    try:
        cursor = max(after, int(request.headers.get("Last-Event-ID", "0")))
        if cursor >= 2**63:
            raise ValueError
    except ValueError as exc:
        raise HTTPException(422, "Last-Event-ID must be a valid event number.") from exc
    store = request.app.state.store
    async with store.engine.connect() as connection:
        require_row(await one(connection, "SELECT id FROM bots WHERE id = :id", id=bot_id), "Bot")

    async def events():
        nonlocal cursor
        caught_up = False
        heartbeat = monotonic()
        yield "retry: 2000\n\n"
        while not await request.is_disconnected():
            async with store.engine.connect() as connection:
                rows = await many(connection, """
                    SELECT id, kind, payload FROM events WHERE bot_id = :bot AND id > :cursor ORDER BY id LIMIT 100
                """, bot=bot_id, cursor=cursor)
            for row in rows:
                cursor = row["id"]
                yield f"id: {cursor}\nevent: {row['kind']}\ndata: {json.dumps(row['payload'])}\n\n"
            if rows:
                heartbeat = monotonic()
            elif monotonic() - heartbeat >= 12:
                yield ": heartbeat\n\n"
                heartbeat = monotonic()
            if len(rows) < 100:
                if not caught_up:
                    # Transport open alone does not mean history has been replayed.
                    yield "event: stream_ready\ndata: {}\n\n"
                    caught_up = True
                await asyncio.sleep(0.25)

    return StreamingResponse(events(), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


api.include_router(phase4)
api.include_router(workspace_cleanup)
app.include_router(api)
