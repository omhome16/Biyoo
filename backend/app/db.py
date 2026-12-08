import json

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, create_async_engine

from .config import Settings


class Store:
    def __init__(self, settings: Settings):
        self.engine = create_async_engine(settings.database_url, pool_pre_ping=True)


async def execute(connection: AsyncConnection, statement: str, **values):
    return await connection.execute(text(statement), values)


async def one(connection: AsyncConnection, statement: str, **values):
    row = (await execute(connection, statement, **values)).mappings().one_or_none()
    return dict(row) if row is not None else None


async def many(connection: AsyncConnection, statement: str, **values):
    return [dict(row) for row in (await execute(connection, statement, **values)).mappings()]


async def event(connection: AsyncConnection, bot_id, run_id, kind: str, **payload):
    await execute(
        connection,
        "INSERT INTO events (bot_id, run_id, kind, payload) VALUES (:bot, :run, :kind, CAST(:data AS jsonb))",
        bot=bot_id,
        run=run_id,
        kind=kind,
        data=json.dumps({"bot_id": str(bot_id), "run_id": str(run_id), **payload}),
    )


async def bot_status(connection: AsyncConnection, bot_id, run_id, status: str):
    await execute(connection, "UPDATE bots SET status = :status WHERE id = :bot", status=status, bot=bot_id)
    await event(connection, bot_id, run_id, "status_change", status=status)
