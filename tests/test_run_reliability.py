import unittest
from uuid import uuid4

from langgraph.checkpoint.memory import InMemorySaver

from app.providers import Proposal, demo_team_turn
from app.tools import TOOLS


class RunReliabilityTests(unittest.TestCase):
    def test_demo_does_not_claim_to_build_an_html_game(self):
        result = demo_team_turn({"team_role": "coordinator", "prompt": "Write a blueprint for an HTML game, then build it", "steps": []})
        self.assertIsInstance(result, str)
        self.assertIn("Local model", result)

    def test_demo_greeting_does_not_queue_a_handoff(self):
        result = demo_team_turn({"team_role": "coordinator", "prompt": "hii", "steps": []})
        self.assertIsInstance(result, str)

    def test_repeat_approval_is_for_one_page_and_control_pair(self):
        from app.browser_approvals import repeat_scope

        action = {"page_url": "https://example.test/play", "label": "Word", "button": "Guess", "text": "cat"}
        scope = repeat_scope("browser_submit", action)
        self.assertEqual(scope, repeat_scope("browser_submit", {**action, "text": "dog"}))
        self.assertNotEqual(scope, repeat_scope("browser_submit", {**action, "button": "Delete"}))
        self.assertNotEqual(scope, repeat_scope("browser_submit", {**action, "page_url": "https://example.test/account"}))
        self.assertIsNone(repeat_scope("browser_click", action))

    def test_budget_allows_more_than_eight_steps(self):
        from app.graph import MAX_TOOL_STEPS

        self.assertGreater(MAX_TOOL_STEPS, 16)

    def test_html_is_an_artifact_type(self):
        args = TOOLS["save_artifact"].validate({"filename": "game.html", "content": "<!doctype html><html></html>"})
        self.assertEqual(args["filename"], "game.html")


class ToolBudgetTests(unittest.IsolatedAsyncioTestCase):
    async def exercise(self, *, repeat):
        from app.graph import MAX_TOOL_STEPS, build_graph

        class Provider:
            async def turn(self, state, emit):
                turn = 0 if repeat else len(state["steps"])
                return Proposal("read_file", {"path": f"sample-{turn}.txt"})

        async def dispatch(state, action):
            return {"ok": True, "content": action["arguments"]["path"]}

        async def unused(*args):
            raise AssertionError("The read-only fixture should not emit tokens or request a prior approval.")

        graph = build_graph(InMemorySaver(), Provider(), dispatch, unused, unused)
        run_id = str(uuid4())
        return await graph.ainvoke({"run_id": run_id, "bot_id": str(uuid4()), "steps": []},
                                   {"configurable": {"thread_id": run_id}, "recursion_limit": MAX_TOOL_STEPS * 3 + 8})

    async def test_changing_results_can_run_up_to_the_step_budget(self):
        from app.graph import MAX_TOOL_STEPS

        result = await self.exercise(repeat=False)
        self.assertEqual(len(result["steps"]), MAX_TOOL_STEPS)
        self.assertTrue(result["incomplete"])

    async def test_identical_action_and_result_stop_early(self):
        result = await self.exercise(repeat=True)
        self.assertEqual(len(result["steps"]), 2)
        self.assertTrue(result["incomplete"])
