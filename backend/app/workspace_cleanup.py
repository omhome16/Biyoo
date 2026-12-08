from uuid import UUID

import httpx
from fastapi import APIRouter, HTTPException, Request
from sqlalchemy.exc import DBAPIError

from .contracts import ResetWorkspace
from .db import execute, many, one

router = APIRouter()


@router.delete("/bots/{bot_id}")
async def remove_bot(bot_id: UUID, request: Request):
    return await remove_workspace_data(request, bot_id)


@router.post("/workspace/reset")
async def reset_workspace(body: ResetWorkspace, request: Request):
    return await remove_workspace_data(request, None)


async def remove_workspace_data(request: Request, bot_id: UUID | None):
    state = request.app.state
    async with state.store.engine.begin() as connection:
        # Exclude writers, including schedulers and approval decisions, while allowing reads.
        try:
            await execute(connection, """
                LOCK TABLE bots, runs, handoffs, approval_requests, tool_executions, events, messages,
                    routines, routine_triggers, memories, artifacts IN EXCLUSIVE MODE NOWAIT
            """)
        except DBAPIError as error:
            if getattr(error.orig, "sqlstate", None) != "55P03":
                raise
            raise HTTPException(409, "The workspace is finishing a change. Try again in a moment.") from error

        if bot_id is None:
            bots = await many(connection, "SELECT id FROM bots")
        else:
            bots = await many(connection, """
                WITH team AS (
                    SELECT id, researcher_id, writer_id FROM bots
                    WHERE team_role = 'coordinator' AND :bot IN (id, researcher_id, writer_id)
                )
                SELECT id FROM bots WHERE id = :bot OR owner_id = :bot OR EXISTS (
                    SELECT FROM team WHERE bots.id IN (team.id, team.researcher_id, team.writer_id)
                )
            """, bot=bot_id)
            if not bots:
                raise HTTPException(404, "Bot not found.")

        ids = [bot["id"] for bot in bots]
        if await one(connection, "SELECT id FROM runs WHERE bot_id = ANY(:ids) AND status = 'RUNNING' LIMIT 1", ids=ids):
            raise HTTPException(409, "Work is in progress. Try again once the active action finishes.")
        if await one(connection, """
            SELECT h.id FROM handoffs h JOIN runs parent ON parent.id = h.parent_run_id
            WHERE h.specialist_id = ANY(:ids) AND NOT (parent.bot_id = ANY(:ids))
                AND parent.status IN ('QUEUED', 'RUNNING', 'WAITING_APPROVAL', 'WAITING_HANDOFF') LIMIT 1
        """, ids=ids):
            raise HTTPException(409, "Finish this specialist’s assignment in the main chat before deleting it.")

        handoffs = await many(connection, """
            DELETE FROM handoffs WHERE specialist_id = ANY(:ids) OR parent_run_id IN (
                SELECT id FROM runs WHERE bot_id = ANY(:ids)
            ) OR child_run_id IN (SELECT id FROM runs WHERE bot_id = ANY(:ids)) RETURNING id
        """, ids=ids)
        await execute(connection, """
            DELETE FROM routine_triggers WHERE routine_id IN (SELECT id FROM routines WHERE bot_id = ANY(:ids))
                OR run_id IN (SELECT id FROM runs WHERE bot_id = ANY(:ids))
        """, ids=ids)
        await execute(connection, "UPDATE runs SET approval_id = NULL WHERE bot_id = ANY(:ids)", ids=ids)
        await execute(connection, "DELETE FROM tool_executions WHERE run_id IN (SELECT id FROM runs WHERE bot_id = ANY(:ids))", ids=ids)
        for table in ("approval_requests", "events", "messages", "memories", "artifacts"):
            await execute(connection, f"DELETE FROM {table} WHERE bot_id = ANY(:ids)", ids=ids)
        for table in ("checkpoints", "checkpoint_writes", "checkpoint_blobs"):
            if bot_id is None:
                await execute(connection, f"DELETE FROM {table}")
            else:
                await execute(connection, f"""
                    DELETE FROM {table} WHERE thread_id IN (SELECT id::text FROM runs WHERE bot_id = ANY(:ids))
                """, ids=ids)
        await execute(connection, "DELETE FROM runs WHERE bot_id = ANY(:ids)", ids=ids)
        await execute(connection, "DELETE FROM routines WHERE bot_id = ANY(:ids)", ids=ids)
        await execute(connection, "DELETE FROM bots WHERE id = ANY(:ids)", ids=ids)

        # Files are removed after the database has validated all dependencies. Missing paths are safe to retry.
        try:
            response = await state.client.post(f"{state.settings.sandbox_url.rstrip('/')}/files/purge", json={
                "reset": bot_id is None, "bot_ids": [str(bot) for bot in ids],
                "handoff_ids": [str(handoff["id"]) for handoff in handoffs],
            }, timeout=45)
            if response.status_code == 423:
                raise HTTPException(409, "Hand back the shared computer before deleting workspace data.")
            response.raise_for_status()
        except httpx.HTTPError as error:
            raise HTTPException(502, "Workspace file cleanup did not finish. Retry the deletion to finish it.") from error

    return {"deleted_bot_ids": ids}
