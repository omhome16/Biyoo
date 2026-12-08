from .db import execute, one


async def delete_chat(connection, bot_id):
    """Remove one bot's transcript and saved context while keeping artifact references."""
    messages = await execute(connection, "DELETE FROM messages WHERE bot_id = :bot", bot=bot_id)
    await execute(connection, "DELETE FROM events WHERE bot_id = :bot", bot=bot_id)
    await execute(connection, """
        UPDATE runs SET chat_deleted_at = now(), prompt = '', answer = NULL, error = NULL, approval_id = NULL
        WHERE bot_id = :bot AND chat_deleted_at IS NULL
    """, bot=bot_id)
    await execute(connection, "DELETE FROM approval_requests WHERE bot_id = :bot", bot=bot_id)
    await execute(connection, """
        UPDATE handoffs SET task = '', summary = NULL
        WHERE parent_run_id IN (SELECT id FROM runs WHERE bot_id = :bot AND chat_deleted_at IS NOT NULL)
    """, bot=bot_id)
    await execute(connection, """
        DELETE FROM tool_executions t USING runs r
        WHERE t.run_id = r.id AND r.bot_id = :bot AND r.chat_deleted_at IS NOT NULL
        AND NOT EXISTS (SELECT FROM artifacts a WHERE a.id = t.id)
    """, bot=bot_id)
    await execute(connection, """
        UPDATE tool_executions t SET arguments = '{}'::jsonb, result = NULL
        FROM runs r WHERE t.run_id = r.id AND r.bot_id = :bot AND r.chat_deleted_at IS NOT NULL
    """, bot=bot_id)
    # The LangGraph Postgres saver keys its three tables by the run UUID as text.
    for table in ("checkpoints", "checkpoint_blobs", "checkpoint_writes"):
        await execute(connection, f"""
            DELETE FROM {table} saved USING runs r
            WHERE saved.thread_id = CAST(r.id AS text) AND r.bot_id = :bot AND r.chat_deleted_at IS NOT NULL
        """, bot=bot_id)
    reset = await one(connection, """
        INSERT INTO events (bot_id, kind, payload)
        VALUES (:bot, 'chat_deleted', jsonb_build_object('bot_id', CAST(:bot AS text)))
        RETURNING id
    """, bot=bot_id)
    return {"deleted_messages": messages.rowcount, "event_id": str(reset["id"])}
