"""Exercise the real router and graph with no external services."""
import unittest
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command

from app.graph import build_graph
from app.main import api
from app.providers import Proposal
from app.runtime import pending_interrupt


class ApprovalRecovery(unittest.IsolatedAsyncioTestCase):
    async def test_rebuilt_graph_respects_decision(self):
        class Provider:
            async def turn(self, state, emit):
                if state["steps"]:
                    return "Finished"
                return Proposal("mock_external_send", dict(recipient="fixture", subject="Plan", body="Review"))

        for decision in ("APPROVED", "REJECTED"):
            with self.subTest(decision=decision):
                saver = InMemorySaver()
                dispatch = AsyncMock(return_value={"ok": True})
                run = str(uuid4())
                config = {"configurable": {"thread_id": run}}
                graph = build_graph(saver, Provider(), dispatch, AsyncMock(), AsyncMock())
                await graph.ainvoke(dict(run_id=run, bot_id=str(uuid4()), steps=[]), config)
                dispatch.assert_not_awaited()
                rebuilt = build_graph(saver, Provider(), dispatch, AsyncMock(), AsyncMock())
                pause = pending_interrupt(await rebuilt.aget_state(config))
                result = await rebuilt.ainvoke(Command(resume=dict(
                    decision=decision, approval_id=pause["approval_id"])), config)
                if decision == "APPROVED":
                    dispatch.assert_awaited_once()
                    self.assertEqual(dispatch.await_args.args[1]["id"], pause["approval_id"])
                else:
                    dispatch.assert_not_awaited()
                    self.assertTrue(result["rejected"])


class ApprovalAPI(unittest.TestCase):
    def test_stale_decision_and_invalid_edits(self):
        app = FastAPI()
        app.include_router(api)
        app.state.store = MagicMock()
        url = f"/api/v1/approvals/{uuid4()}/resolve"
        with TestClient(app) as client, patch("app.main.one", new_callable=AsyncMock) as one:
            one.return_value = {"status": "APPROVED"}
            self.assertEqual(client.post(url, json={"decision": "APPROVED"}).status_code, 409)
            one.return_value = {"status": "PENDING"}
            self.assertEqual(client.post(url, json={"decision": "REJECTED", "modified_args": {}}).status_code, 422)
