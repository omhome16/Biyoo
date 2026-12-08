import unittest

from pydantic import ValidationError


class WorkspaceResetTests(unittest.TestCase):
    def test_delete_bot_and_reset_are_explicit_api_operations(self):
        from app.main import app

        paths = app.openapi()["paths"]
        self.assertIn("delete", paths["/api/v1/bots/{bot_id}"])
        self.assertIn("post", paths["/api/v1/workspace/reset"])

    def test_reset_requires_confirmation(self):
        from app.contracts import ResetWorkspace

        with self.assertRaises(ValidationError):
            ResetWorkspace(confirmation="delete")
        self.assertEqual(ResetWorkspace(confirmation="RESET").confirmation, "RESET")
