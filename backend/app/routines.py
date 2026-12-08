import hashlib
import hmac
from datetime import UTC, datetime
from uuid import uuid4
from zoneinfo import ZoneInfo

from croniter import croniter

from .db import bot_status, event, execute, many, one


def next_occurrence(expression: str, timezone: str, after: datetime) -> datetime:
    if len(expression.split()) != 5:
        raise ValueError("Use a five-field cron expression.")
    return croniter(expression, after.astimezone(ZoneInfo(timezone))).get_next(datetime).astimezone(UTC)


def webhook_signature(secret: str, delivery: str, body: bytes) -> str:
    return "sha256=" + hmac.new(secret.encode(), delivery.encode() + b"." + body, hashlib.sha256).hexdigest()


def verify_webhook(secret: str, delivery: str, body: bytes, provided: str) -> bool:
    return provided.isascii() and hmac.compare_digest(webhook_signature(secret, delivery, body), provided)


async def lock_bot(connection, bot_id):
    return await one(connection, "SELECT id, team_role FROM bots WHERE id = :id FOR UPDATE", id=bot_id)


async def active_run(connection, bot_id):
    return await one(connection, """
        SELECT id FROM runs WHERE bot_id = :bot AND status IN ('QUEUED', 'RUNNING', 'WAITING_APPROVAL', 'WAITING_HANDOFF')
    """, bot=bot_id)


async def create_run(connection, bot_id, prompt, *, skill=None, routine=None, source=None, handoff=None, assignee=None):
    run_id = uuid4()
    await execute(connection, """
        INSERT INTO runs (id, bot_id, status, prompt, skill, routine_id, assignee)
        VALUES (:id, :bot, 'QUEUED', :prompt, :skill, :routine, :assignee)
    """, id=run_id, bot=bot_id, prompt=prompt, skill=skill,
        routine=routine["id"] if routine else None, assignee=assignee)
    if handoff:
        await event(connection, bot_id, run_id, "handoff_assignment", content=prompt, name=handoff["coordinator_name"])
    elif routine:
        await event(connection, bot_id, run_id, "routine_started", content=prompt, name=routine["name"], source=source)
    else:
        await execute(connection, """
            INSERT INTO messages (bot_id, run_id, role, content) VALUES (:bot, :run, 'user', :message)
        """, bot=bot_id, run=run_id, message=prompt)
        await event(connection, bot_id, run_id, "user_message", content=prompt, assignee=assignee)
    await bot_status(connection, bot_id, run_id, "THINKING")
    return run_id


async def enqueue_trigger(connection, routine_id, source, key):
    return await one(connection, """
        INSERT INTO routine_triggers (id, routine_id, source, trigger_key)
        VALUES (:id, :routine, :source, :key)
        ON CONFLICT (routine_id, source, trigger_key) DO UPDATE SET trigger_key = excluded.trigger_key
        RETURNING id, run_id
    """, id=uuid4(), routine=routine_id, source=source, key=key)


async def tick(store):
    now = datetime.now(UTC)
    async with store.engine.connect() as connection:
        due = await many(connection, """
            SELECT id FROM routines WHERE enabled AND next_at <= :now ORDER BY next_at LIMIT 100
        """, now=now)
    for candidate in due:
        async with store.engine.begin() as connection:
            routine = await one(connection, """
                SELECT * FROM routines WHERE id = :id AND enabled AND next_at <= :now FOR UPDATE SKIP LOCKED
            """, id=candidate["id"], now=now)
            if routine is None:
                continue
            pending = await one(connection, """
                SELECT id FROM routine_triggers WHERE routine_id = :id AND source = 'cron' AND run_id IS NULL LIMIT 1
            """, id=routine["id"])
            if not pending:
                await enqueue_trigger(connection, routine["id"], "cron", routine["next_at"].astimezone(UTC).isoformat())
            following = next_occurrence(routine["cron"], routine["timezone"], now)
            await execute(connection, "UPDATE routines SET next_at = :next WHERE id = :id",
                          next=following, id=routine["id"])

    async with store.engine.connect() as connection:
        ready = await many(connection, """
            SELECT t.id FROM routine_triggers t JOIN routines r ON r.id = t.routine_id
            WHERE r.enabled AND t.run_id IS NULL AND NOT EXISTS (
                SELECT FROM runs WHERE bot_id = r.bot_id AND status IN ('QUEUED', 'RUNNING', 'WAITING_APPROVAL', 'WAITING_HANDOFF')
            ) ORDER BY t.created_at, t.id LIMIT 100
        """)
    for candidate in ready:
        async with store.engine.begin() as connection:
            ready_job = await one(connection, """
                SELECT t.id AS trigger_id, t.source, r.id, r.bot_id, r.prompt, r.skill, r.name
                FROM routine_triggers t JOIN routines r ON r.id = t.routine_id
                WHERE t.id = :id AND t.run_id IS NULL AND r.enabled FOR UPDATE OF r, t SKIP LOCKED
            """, id=candidate["id"])
            if ready_job is None:
                continue
            bot_id = ready_job["bot_id"]
            await lock_bot(connection, bot_id)
            if await active_run(connection, bot_id):
                continue
            run_id = await create_run(connection, bot_id, ready_job["prompt"], skill=ready_job["skill"],
                                      routine=ready_job, source=ready_job["source"])
            await execute(connection, "UPDATE routine_triggers SET run_id = :run WHERE id = :id",
                          run=run_id, id=ready_job["trigger_id"])
