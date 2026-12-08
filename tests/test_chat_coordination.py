import unittest

from pydantic import ValidationError

from app.contracts import SendMessage


class CoordinationTests(unittest.TestCase):
    def test_request_can_name_one_specialist(self):
        message = SendMessage(content="Summarize the workspace", assignee="researcher")
        self.assertEqual(message.assignee, "researcher")
        with self.assertRaises(ValidationError):
            SendMessage(content="Summarize the workspace", assignee="unassigned-agent")

    def test_direct_assignment_uses_exactly_the_selected_specialist(self):
        from app.graph import assigned_turn

        state = {"assignee": "writer", "prompt": "Draft this report", "steps": []}
        proposal = assigned_turn(state)
        self.assertEqual(proposal.name, "delegate_task")
        self.assertEqual(proposal.arguments, {"specialist": "writer", "task": "Draft this report"})
        state["steps"] = [{"result": {"ok": True, "summary": "Draft ready."}}]
        result = assigned_turn(state)
        self.assertIn("Writer", result)
        self.assertIn("Draft ready.", result)

    def test_deleted_chat_is_exposed_as_an_explicit_api_operation(self):
        from app.main import app

        self.assertIn("delete", app.openapi()["paths"]["/api/v1/bots/{bot_id}/messages"])

    def test_direct_writer_without_inputs_only_gets_the_save_tool(self):
        from app.providers import run_guidance
        from app.tools import tools_for_skill

        state = {"team_role": "writer", "handoff_inputs": []}
        self.assertEqual(set(tools_for_skill(None, "writer", handoff_inputs=[])), {"save_artifact"})
        self.assertNotIn("read_handoff", run_guidance(state))
        state["handoff_inputs"] = ["f767a015-481e-4a68-ad32-77b927b2b460"]
        self.assertIn("read_handoff", tools_for_skill(None, "writer", handoff_inputs=state["handoff_inputs"]))
        self.assertIn(state["handoff_inputs"][0], run_guidance(state))
