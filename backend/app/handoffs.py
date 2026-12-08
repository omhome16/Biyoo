import json
import re
from uuid import UUID, uuid4

from .db import bot_status, event, execute, many, one
from .routines import active_run, create_run, lock_bot


class HandoffPending(Exception):
    """The graph resumes its tool node after the specialist finishes."""


async def parent_context(connection, child_run_id):
    return await one(connection, """
        SELECT h.id, h.parent_run_id, p.bot_id AS parent_bot_id, b.name AS specialist_name
        FROM handoffs h JOIN runs p ON p.id = h.parent_run_id JOIN bots b ON b.id = h.specialist_id
        WHERE h.child_run_id = :child
    """, child=child_run_id)


async def delegate(connection, run_id, bot_id, call_id, arguments):
    existing = await one(connection, """
        SELECT h.id, h.state, h.child_run_id, h.summary, a.path
        FROM handoffs h LEFT JOIN artifacts a ON a.id = h.artifact_id WHERE h.id = :id
    """, id=call_id)
    if existing:
        if existing["state"] in {"QUEUED", "WORKING"}:
            return None
        if existing["state"] == "FAILED":
            return {"ok": False, "error": existing["summary"]}
        return {"ok": True, "handoff_id": str(call_id), "path": existing["path"], "summary": existing["summary"]}

    owner = await one(connection, """
        SELECT team_role, is_main, researcher_id, writer_id, model_name, model_provider FROM bots WHERE id = :bot
    """, bot=bot_id)
    if owner is None:
        return {"ok": False, "error": "The bot assigning this work is unavailable."}
    previous = await many(connection, """
        SELECT id, state, artifact_id FROM handoffs WHERE parent_run_id = :run
    """, run=run_id)
    if len(previous) >= 4:
        return {"ok": False, "error": "This run has reached its four-handoff limit."}
    available = {str(item["id"]) for item in previous if item["state"] == "COMPLETED" and item["artifact_id"]}
    if not set(arguments["inputs"]) <= available:
        return {"ok": False, "error": "Use completed handoff IDs from this run."}
    if owner["is_main"] and "name" in arguments:
        specialist = await one(connection, """
            SELECT id, name FROM bots WHERE owner_id = :owner AND lower(name) = lower(:name)
        """, owner=bot_id, name=arguments["name"])
        if specialist is None:
            specialist = await one(connection, """
                INSERT INTO bots (id, name, role, system_prompt, model_provider, model_name, owner_id)
                VALUES (:id, :name, 'Specialist', :instructions, :provider, :model, :owner) RETURNING id, name
            """, id=uuid4(), name=arguments["name"], instructions=arguments["instructions"], owner=bot_id,
                provider=owner["model_provider"], model=owner["model_name"])
    elif owner["team_role"] == "coordinator" and "specialist" in arguments:
        specialist = await one(connection, "SELECT id, name FROM bots WHERE id = :id AND team_role = :role",
                               id=owner[arguments["specialist"] + "_id"], role=arguments["specialist"])
        if specialist is None:
            return {"ok": False, "error": "This specialist is not assigned to the team."}
    else:
        return {"ok": False, "error": "This bot cannot assign a specialist."}
    await execute(connection, """
        INSERT INTO handoffs (id, parent_run_id, specialist_id, task, input_ids)
        VALUES (:id, :run, :specialist, :task, CAST(:inputs AS jsonb))
    """, id=call_id, run=run_id, specialist=specialist["id"], task=arguments["task"],
        inputs=json.dumps(list(dict.fromkeys(arguments["inputs"]))))
    await event(connection, bot_id, run_id, "handoff_queued", handoff_id=str(call_id),
                specialist_name=specialist["name"], content=arguments["task"], status="QUEUED")
    return None


async def tick_handoffs(store):
    async with store.engine.connect() as connection:
        queued = await many(connection, """
            SELECT h.id FROM handoffs h JOIN runs p ON p.id = h.parent_run_id
            WHERE h.state = 'QUEUED' AND p.status = 'WAITING_HANDOFF'
            AND NOT EXISTS (
                SELECT FROM runs WHERE bot_id = h.specialist_id
                AND status IN ('QUEUED', 'RUNNING', 'WAITING_APPROVAL', 'WAITING_HANDOFF')
            ) ORDER BY h.created_at, h.id LIMIT 100
        """)
    for item in queued:
        async with store.engine.begin() as connection:
            handoff = await one(connection, """
                SELECT h.*, p.bot_id AS parent_bot_id, c.name AS coordinator_name, s.name AS specialist_name
                FROM handoffs h JOIN runs p ON p.id = h.parent_run_id JOIN bots c ON c.id = p.bot_id
                JOIN bots s ON s.id = h.specialist_id
                WHERE h.id = :id AND h.state = 'QUEUED' AND p.status = 'WAITING_HANDOFF'
                FOR UPDATE OF h SKIP LOCKED
            """, id=item["id"])
            if handoff is None:
                continue
            specialist = handoff["specialist_id"]
            await lock_bot(connection, specialist)
            if await active_run(connection, specialist):
                continue
            child = await create_run(connection, specialist, handoff["task"], handoff=handoff)
            await execute(connection, "UPDATE handoffs SET state = 'WORKING', child_run_id = :child WHERE id = :id",
                          child=child, id=handoff["id"])
            await event(connection, handoff["parent_bot_id"], handoff["parent_run_id"], "handoff_started",
                        handoff_id=str(handoff["id"]), specialist_name=handoff["specialist_name"],
                        specialist_bot_id=str(specialist), specialist_run_id=str(child), status="WORKING")


async def finish_handoff(connection, child_run_id, *, answer=None, error=None, rejected=False):
    handoff = await parent_context(connection, child_run_id)
    if handoff is None:
        return
    artifact = await one(connection, """
        SELECT a.* FROM artifacts a JOIN tool_executions t ON t.id = a.id
        WHERE a.run_id = :run ORDER BY t.created_at DESC, a.id DESC LIMIT 1
    """, run=child_run_id)
    if rejected:
        error = "A specialist action was rejected."
    if artifact is None:
        error = error or "The specialist did not save an artifact."
    status = "FAILED" if error else "COMPLETED"
    summary = " ".join(re.split(r"(?<=[.!?])\s+", " ".join((error or answer or "Artifact saved.").split()), maxsplit=3)[:3])[:500]
    await execute(connection, """
        UPDATE handoffs SET state = :status, artifact_id = :artifact, summary = :summary WHERE id = :id
    """, status=status, id=handoff["id"], artifact=artifact["id"] if status == "COMPLETED" else None, summary=summary)
    parent_bot, parent_run = handoff["parent_bot_id"], handoff["parent_run_id"]
    await event(connection, parent_bot, parent_run, "handoff_finished", handoff_id=str(handoff["id"]),
                specialist_name=handoff["specialist_name"], status=status, summary=summary)
    if status == "COMPLETED":
        await event(connection, parent_bot, parent_run, "artifact", artifact_id=str(artifact["id"]),
                    filename=artifact["filename"], size_bytes=artifact["size_bytes"])
    resumed = await one(connection, """
        UPDATE runs SET status = 'QUEUED' WHERE id = :id AND status = 'WAITING_HANDOFF' RETURNING id
    """, id=parent_run)
    if resumed:
        await bot_status(connection, parent_bot, parent_run, "THINKING")


async def handoff_path(connection, run_id, handoff_id):
    return await one(connection, """
        SELECT a.path FROM handoffs h JOIN artifacts a ON a.id = h.artifact_id
        WHERE h.id = :id AND h.state = 'COMPLETED' AND (
            h.parent_run_id = :run OR EXISTS (
                SELECT FROM handoffs child WHERE child.child_run_id = :run
                AND child.parent_run_id = h.parent_run_id AND jsonb_exists(child.input_ids, :key)
            )
        )
    """, id=UUID(handoff_id), run=run_id, key=handoff_id)
