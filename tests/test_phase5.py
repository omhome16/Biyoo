import unittest

from pydantic import ValidationError

from app.tools import DESKTOP_TOOLS, SKILL_TOOLS, TOOLS, tools_for_skill


class BrowserPolicyTests(unittest.TestCase):
    def test_browser_actions_are_discoverable_and_mutations_need_approval(self):
        self.assertEqual(TOOLS["browser_inspect"].risk, "READ_ONLY")
        for name in ("browser_inspect", "browser_fill", "browser_click"):
            self.assertIn(name, DESKTOP_TOOLS)
        self.assertTrue(TOOLS["browser_fill"].approval_reason)
        self.assertTrue(TOOLS["browser_click"].approval_reason)
        with self.assertRaises(ValidationError):
            TOOLS["browser_fill"].validate({"label": "Email", "text": "sample@example.invalid"})

    def test_report_playbook_keeps_its_original_tools(self):
        self.assertEqual(SKILL_TOOLS["workspace-report"],
                         {"mcp_workspace_status", "save_artifact"})
        self.assertNotIn("browser_fill", tools_for_skill("workspace-report"))


class TeamPolicyTests(unittest.TestCase):
    def test_specialist_prose_becomes_an_artifact_only_after_evidence(self):
        from app.graph import handoff_draft

        state = {"team_role": "researcher", "handoff_id": "sample", "steps": []}
        self.assertIsNone(handoff_draft(state, "The workspace has one file."))
        state["steps"] = [{"name": "mcp_workspace_status", "result": {"areas": ["shared: 1 entry"]}}]
        draft = handoff_draft(state, "The workspace has one file.")
        self.assertEqual(draft.arguments["filename"], "research.md")
        self.assertIn("one file", draft.arguments["content"])

    def test_writer_needs_all_assigned_evidence_before_packaging_a_draft(self):
        from app.graph import handoff_draft

        state = {"team_role": "writer", "handoff_id": "writer", "handoff_inputs": ["first", "second"],
                 "steps": [{"name": "read_handoff", "arguments": {"handoff_id": "first"}, "result": {"content": "Facts"}}]}
        self.assertIsNone(handoff_draft(state, "Report draft."))
        state["steps"].append({"name": "read_handoff", "arguments": {"handoff_id": "second"}, "result": {"content": "More facts"}})
        self.assertEqual(handoff_draft(state, "Report draft.").arguments["filename"], "team-report.md")

    def test_only_coordinators_can_delegate_and_writers_cannot_control_browser(self):
        self.assertIn("delegate_task", tools_for_skill(None, "coordinator"))
        self.assertNotIn("delegate_task", tools_for_skill(None, "researcher"))
        self.assertNotIn("delegate_task", tools_for_skill(None, "assistant"))
        self.assertNotIn("browser_click", tools_for_skill(None, "writer"))
        self.assertIn("read_handoff", tools_for_skill(None, "writer"))

    def test_handoff_targets_are_limited_to_team_roles(self):
        tool = TOOLS["delegate_task"]
        with self.assertRaises(ValidationError):
            tool.validate({"specialist": "coordinator", "task": "Delegate again"})
        with self.assertRaises(ValidationError):
            tool.validate({"specialist": "writer", "task": "Write a report", "inputs": ["/workspace/shared/x.md"]})
