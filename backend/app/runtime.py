import asyncio
import json
import logging
from uuid import UUID

import httpx
from langgraph.types import Command
from psycopg import OperationalError
from psycopg_pool import PoolTimeout
from sqlalchemy.exc import SQLAlchemyError

from .artifact_formats import wants_html
from .browser_approvals import matching_approval
from .db import Store, bot_status, event, execute, many, one
from .graph import MAX_TOOL_STEPS, build_graph
from .handoffs import HandoffPending, delegate, finish_handoff, handoff_path, parent_context
from .mcp_gateway import READ_TOOLS, call_tool
from .memory import memory_tool
from .providers import ProviderError, Providers
from .skills import load_skill
from .tools import DESKTOP_TOOLS, TOOLS, DesktopBusy, Sandbox, apply_edits

logger = logging.getLogger("uvicorn.error")
DATABASE_ERRORS = (SQLAlchemyError, OperationalError, PoolTimeout)


def pending_interrupt(snapshot):
    return next((entry.value for task in snapshot.tasks for entry in task.interrupts), None)


class Runtime:
    def __init__(self, store: Store, saver, providers: Providers, sandbox: Sandbox):
        self.store = store
        self.sandbox = sandbox
        self.graph = build_graph(saver, providers, self.dispatch, self.token, self.repeat_approval)

    async def work(self):
        while True:
            try:
                async with self.store.engine.connect() as connection:
                    queued = await many(connection, "SELECT id FROM runs WHERE status IN ('QUEUED', 'RUNNING') ORDER BY created_at LIMIT 8")
                for run in queued:
                    await self.process(run["id"])
            except DATABASE_ERRORS:
                logger.exception("Database unavailable to the run worker")
            await asyncio.sleep(0.3)

    async def process(self, run_id: UUID):
        lock = int.from_bytes(run_id.bytes[:8], byteorder="big", signed=True)
        async with self.store.engine.connect() as connection:
            locked = (await execute(connection, "SELECT pg_try_advisory_lock(:lock)", lock=lock)).scalar_one()
            await connection.commit()
            if not locked:
                return
            try:
                await self.advance(run_id)
            except (DesktopBusy, HandoffPending):
                pass
            except DATABASE_ERRORS:
                raise
            except ProviderError as exc:
                await self.finish(run_id, error=str(exc))
            except Exception:
                logger.exception("Run %s failed", run_id)
                await self.finish(run_id, error="The runtime encountered an unexpected error.")
            finally:
                await execute(connection, "SELECT pg_advisory_unlock(:lock)", lock=lock)

    async def advance(self, run_id: UUID):
        async with self.store.engine.begin() as connection:
            run = await one(connection, """
                SELECT r.*, b.model_provider, b.model_name, b.role, b.system_prompt, b.team_role,
                       b.is_main, b.owner_id, h.id AS handoff_id, h.input_ids,
                       parent.prompt AS parent_prompt, parent.assignee AS parent_assignee
                FROM runs r JOIN bots b ON b.id = r.bot_id LEFT JOIN handoffs h ON h.child_run_id = r.id
                LEFT JOIN runs parent ON parent.id = h.parent_run_id
                WHERE r.id = :id FOR UPDATE OF r
            """, id=run_id)
            if run is None or run["status"] not in {"QUEUED", "RUNNING"}:
                return
            if run["status"] == "QUEUED":
                await execute(connection, "UPDATE runs SET status = 'RUNNING' WHERE id = :id", id=run_id)
                await bot_status(connection, run["bot_id"], run_id, "WORKING")

        config = {"configurable": {"thread_id": str(run_id)}, "recursion_limit": MAX_TOOL_STEPS * 3 + 8}
        snapshot = await self.graph.aget_state(config)
        if not snapshot.values:
            async with self.store.engine.connect() as connection:
                history = await many(connection, """
                    SELECT role, left(content, 6000) AS content FROM messages
                    WHERE bot_id = :bot AND run_id <> :run ORDER BY id DESC LIMIT 12
                """, bot=run["bot_id"], run=run_id)
                specialists = await many(connection, """
                    SELECT name, left(system_prompt, 220) AS role FROM bots WHERE owner_id = :owner ORDER BY name
                """, owner=run["bot_id"]) if run["is_main"] else []
            team_role = "main" if run["is_main"] else "specialist" if run["owner_id"] else run["team_role"]
            await self.graph.ainvoke({
                "run_id": str(run_id), "bot_id": str(run["bot_id"]), "provider": run["model_provider"],
                "model": run["model_name"], "role": run["role"], "system_prompt": run["system_prompt"],
                "prompt": run["prompt"], "history": [] if run["handoff_id"] else list(reversed(history)), "steps": [],
                "skill": run["skill"], "skill_text": load_skill(run["skill"]) if run["skill"] else "",
                "team_role": team_role, "specialists": specialists,
                "handoff_id": str(run["handoff_id"]) if run["handoff_id"] else None,
                "handoff_inputs": run["input_ids"] or [],
                "assignee": run["assignee"], "direct_assignment": bool(run["parent_assignee"]),
                "original_request": run["parent_prompt"] if run["parent_prompt"] != run["prompt"] else None,
                "artifact_format": "html" if (team_role in {"assistant", "main", "writer"}
                and wants_html(run["parent_prompt"] or run["prompt"])) or (team_role == "specialist" and wants_html(run["prompt"])) else None,
            }, config)
        elif pause := pending_interrupt(snapshot):
            async with self.store.engine.connect() as connection:
                approval = await one(connection, "SELECT * FROM approval_requests WHERE id = :id", id=UUID(pause["approval_id"]))
            if approval is None or approval["status"] == "PENDING":
                await self.wait_for_approval(run, pause)
                return
            await self.graph.ainvoke(Command(resume={
                "approval_id": str(approval["id"]), "decision": approval["status"],
                "modified_args": approval["modified_args"],
            }), config)
        elif snapshot.next:
            await self.graph.ainvoke(None, config)

        snapshot = await self.graph.aget_state(config)
        if pause := pending_interrupt(snapshot):
            await self.wait_for_approval(run, pause)
        elif snapshot.values.get("answer") and not snapshot.next:
            await self.finish(run_id, answer=snapshot.values["answer"], rejected=snapshot.values.get("rejected", False),
                              incomplete=snapshot.values.get("incomplete", False))
        else:
            raise RuntimeError("A run must finish with an answer or an approval request.")

    async def wait_for_approval(self, run: dict, pause: dict):
        approval_id = UUID(pause["approval_id"])
        async with self.store.engine.begin() as connection:
            created = await one(connection, """
                INSERT INTO approval_requests (id, bot_id, run_id, tool_name, risk_tier, reason, proposed_args, editable_fields)
                VALUES (:id, :bot, :run, :tool, :risk, :reason, CAST(:args AS jsonb), CAST(:editable AS jsonb))
                ON CONFLICT (id) DO NOTHING RETURNING id
            """, id=approval_id, bot=run["bot_id"], run=run["id"], tool=pause["tool_name"], risk=pause["risk_tier"],
                reason=pause["reason"], args=json.dumps(pause["proposed_args"]), editable=json.dumps(pause["editable_fields"]))
            await execute(connection, "UPDATE runs SET status = 'WAITING_APPROVAL', approval_id = :approval WHERE id = :id",
                          approval=approval_id, id=run["id"])
            await bot_status(connection, run["bot_id"], run["id"], "WAITING_APPROVAL")
            if created:
                await event(connection, run["bot_id"], run["id"], "approval_required", **pause)
                if handoff := await parent_context(connection, run["id"]):
                    await event(connection, handoff["parent_bot_id"], handoff["parent_run_id"], "approval_required",
                                **pause, specialist_name=handoff["specialist_name"])

    async def finish(self, run_id: UUID, *, answer: str | None = None, error: str | None = None,
                     rejected: bool = False, incomplete: bool = False):
        status = "FAILED" if error else "INCOMPLETE" if incomplete else "COMPLETED"
        async with self.store.engine.begin() as connection:
            run = await one(connection, """
                UPDATE runs SET status = :status, answer = :answer, error = :error, completed_at = now()
                WHERE id = :id AND status IN ('QUEUED', 'RUNNING') RETURNING bot_id
            """, id=run_id, status=status, answer=answer, error=error)
            if run is None:
                return
            if answer:
                await execute(connection, "INSERT INTO messages (bot_id, run_id, role, content) VALUES (:bot, :run, 'assistant', :message)",
                              bot=run["bot_id"], run=run_id, message=answer)
                await event(connection, run["bot_id"], run_id, "assistant_message", content=answer)
            await bot_status(connection, run["bot_id"], run_id, "ERROR" if error else "IDLE")
            await event(connection, run["bot_id"], run_id, f"run_{status.lower()}", status=status, error=error)
            await finish_handoff(connection, run_id, answer=answer, error=error or (answer if incomplete else None),
                                 rejected=rejected)

    async def token(self, bot_id: str, run_id: str, draft_id: str, content: str):
        async with self.store.engine.begin() as connection:
            await event(connection, UUID(bot_id), UUID(run_id), "token", draft_id=draft_id, content=content)

    async def repeat_approval(self, state, action):
        async with self.store.engine.connect() as connection:
            approval = await matching_approval(connection, UUID(state["bot_id"]), UUID(state["run_id"]),
                                               action["name"], action["requested_args"], exclude=UUID(action["id"]))
        return str(approval["id"]) if approval else None

    async def dispatch(self, state: dict, action: dict) -> dict:
        run_id, bot_id, execution_id = (UUID(value) for value in (state["run_id"], state["bot_id"], action["id"]))
        name, arguments = action["name"], action["arguments"]
        tool = TOOLS[name]
        if name in {"delegate_task", "assign_specialist"}:
            return await self.dispatch_handoff(run_id, bot_id, execution_id, name, arguments)
        if name in DESKTOP_TOOLS and await self.sandbox.desktop_occupied():
            async with self.store.engine.begin() as connection:
                await self.block_for_desktop(connection, bot_id, run_id, name)
            raise DesktopBusy
        async with self.store.engine.begin() as connection:
            if tool.approval_reason:
                approval = await one(connection, """
                    SELECT * FROM approval_requests WHERE id = :id AND bot_id = :bot AND run_id = :run
                    AND status = 'APPROVED' AND tool_name = :tool
                """, id=execution_id, bot=bot_id, run=run_id, tool=name)
                if approval:
                    approved = apply_edits(name, approval["proposed_args"], approval["modified_args"]) == arguments
                else:
                    repeat = await matching_approval(connection, bot_id, run_id, name, arguments, exclude=execution_id)
                    approved = repeat is not None and str(repeat["id"]) == action.get("repeat_approval_id")
                if not approved:
                    raise RuntimeError("The tool call does not match a durable approval.")

            previous = await one(connection, "SELECT status, result FROM tool_executions WHERE id = :id", id=execution_id)
            if previous is not None and previous["status"] != "WAITING":
                if previous["status"] != "STARTED":
                    return previous["result"]
                if name != "save_artifact":
                    result = {"ok": False, "error": "The previous execution outcome is unknown. The tool was not retried."}
                    await self.save_result(connection, bot_id, run_id, execution_id, name, "UNKNOWN", result)
                    return result

            if previous:
                await execute(connection, "UPDATE tool_executions SET status = 'STARTED' WHERE id = :id", id=execution_id)
            else:
                await execute(connection, """
                    INSERT INTO tool_executions (id, run_id, tool_name, arguments, status)
                    VALUES (:id, :run, :tool, CAST(:arguments AS jsonb), 'STARTED')
                """, id=execution_id, run=run_id, tool=name, arguments=json.dumps(arguments))
                visible_args = {"source_tag": arguments["source_tag"]} if name == "save_memory" else arguments
                await event(connection, bot_id, run_id, "tool_start", tool_name=name, execution_id=action["id"],
                            arguments=visible_args, repeat_approval_id=action.get("repeat_approval_id"))
            if name in {"save_memory", "search_memory"}:
                result = await memory_tool(connection, bot_id, execution_id, name, arguments)
                await self.save_result(connection, bot_id, run_id, execution_id, name, "COMPLETED", result)
                return result
            if name == "mock_external_send":
                # The receipt and its execution row commit together. There is no external side effect.
                result = {"ok": True, "mock": True, "receipt_id": action["id"], **arguments}
                await self.save_result(connection, bot_id, run_id, execution_id, name, "COMPLETED", result)
                return result

        try:
            if name in READ_TOOLS:
                result = await call_tool(str(bot_id), name, arguments)
            elif name == "read_handoff":
                async with self.store.engine.connect() as connection:
                    target = await handoff_path(connection, run_id, arguments["handoff_id"])
                if target:
                    result = await self.sandbox.call("files/read", {"path": target["path"]})
                else:
                    result = {"ok": False, "error": "This handoff is unavailable to the current run."}
            elif name == "save_artifact":
                filename = arguments["filename"]
                if handoff_id := state.get("handoff_id"):
                    article_path = f"/workspace/shared/{handoff_id}/{execution_id}/{filename}"
                else:
                    article_path = f"/workspace/artifacts/{bot_id}/{run_id}/{execution_id}/{filename}"
                result = await self.sandbox.call("files/write", {"path": article_path, "content": arguments["content"]})
                if result.get("ok", True):
                    result.update(artifact_id=str(execution_id), filename=arguments["filename"])
            else:
                result = await self.sandbox.run(str(bot_id), name, arguments, run_id=str(run_id))
            status = "COMPLETED" if result.get("ok", True) else "FAILED"
        except DesktopBusy:
            # A 423 proves the sandbox declined the call before running it.
            async with self.store.engine.begin() as connection:
                await execute(connection, "UPDATE tool_executions SET status = 'WAITING' WHERE id = :id", id=execution_id)
                await self.block_for_desktop(connection, bot_id, run_id, name)
            raise
        except httpx.RequestError:
            status = "UNKNOWN"
            result = {"ok": False, "error": "The sandbox did not confirm the outcome. The tool was not retried."}
        async with self.store.engine.begin() as connection:
            changed = await one(connection, "UPDATE bots SET status = 'WORKING' WHERE id = :id AND status = 'BLOCKED' RETURNING id", id=bot_id)
            if changed:
                await event(connection, bot_id, run_id, "status_change", status="WORKING")
            if name == "save_artifact" and status == "COMPLETED":
                await execute(connection, """
                    INSERT INTO artifacts (id, bot_id, run_id, filename, path, size_bytes)
                    VALUES (:id, :bot, :run, :filename, :path, :size)
                """, id=execution_id, bot=bot_id, run=run_id, filename=result["filename"],
                    path=result["path"], size=result["size_bytes"])
                await event(connection, bot_id, run_id, "artifact", artifact_id=str(execution_id),
                            filename=result["filename"], size_bytes=result["size_bytes"])
            await self.save_result(connection, bot_id, run_id, execution_id, name, status, result)
        return result

    async def dispatch_handoff(self, run_id, bot_id, execution_id, name, arguments):
        async with self.store.engine.begin() as connection:
            started = await one(connection, """
                INSERT INTO tool_executions (id, run_id, tool_name, arguments, status)
                VALUES (:id, :run, :name, CAST(:args AS jsonb), 'STARTED')
                ON CONFLICT (id) DO NOTHING RETURNING id
            """, id=execution_id, run=run_id, name=name, args=json.dumps(arguments))
            if started:
                await event(connection, bot_id, run_id, "tool_start", tool_name=name,
                            execution_id=str(execution_id), arguments=arguments)
            else:
                previous = await one(connection, "SELECT status, result FROM tool_executions WHERE id = :id", id=execution_id)
                if previous["status"] != "STARTED":
                    return previous["result"]
            result = await delegate(connection, run_id, bot_id, execution_id, arguments)
            if result is not None:
                await self.save_result(connection, bot_id, run_id, execution_id, name,
                                       "COMPLETED" if result["ok"] else "FAILED", result)
                return result
            await execute(connection, "UPDATE runs SET status = 'WAITING_HANDOFF' WHERE id = :id", id=run_id)
            await bot_status(connection, bot_id, run_id, "WAITING_HANDOFF")
        raise HandoffPending

    @staticmethod
    async def block_for_desktop(connection, bot_id, run_id, name):
        changed = await one(connection, "UPDATE bots SET status = 'BLOCKED' WHERE id = :id AND status <> 'BLOCKED' RETURNING id", id=bot_id)
        if changed:
            await event(connection, bot_id, run_id, "status_change", status="BLOCKED", tool_name=name,
                        reason="Waiting for the person using the shared computer.")

    @staticmethod
    async def save_result(connection, bot_id, run_id, execution_id, name, status, result):
        await execute(connection, "UPDATE tool_executions SET status = :status, result = CAST(:result AS jsonb) WHERE id = :id",
                      status=status, result=json.dumps(result), id=execution_id)
        await event(connection, bot_id, run_id, "tool_end", tool_name=name, execution_id=str(execution_id),
                    status=status, result={key: value for key, value in result.items() if key != "data"})
