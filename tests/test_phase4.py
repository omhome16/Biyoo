import json
import unittest
from datetime import UTC, datetime

import httpx

from app.config import Settings
from app.providers import Proposal, Providers


class PhaseFourTests(unittest.IsolatedAsyncioTestCase):
    async def test_local_provider_uses_configured_endpoint_and_validates_tool_arguments(self):
        def respond(request):
            self.assertEqual(str(request.url), "http://local-model:11434/v1/chat/completions")
            self.assertNotIn("authorization", request.headers)
            payload = json.loads(request.content)
            self.assertEqual(payload["model"], "qwen3:4b")
            choices = [{"finish_reason": "tool_calls", "delta": {"tool_calls": [{
                "index": 0, "id": "call_qwen", "function": {"name": "read_file", "arguments": '{"path":"hello.txt"}'},
            }]}}]
            return httpx.Response(200, text=f"data: {json.dumps({'choices': choices})}\n\ndata: [DONE]\n\n")

        async def emit(_text):
            pass

        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
            providers = Providers(client, Settings(local_model_url="http://local-model:11434/v1"))
            result = await providers.turn({
                "provider": "local", "model": "qwen3:4b", "role": "Assistant", "system_prompt": "Test",
                "prompt": "Read hello.txt", "history": [], "steps": [],
            }, emit)
        self.assertEqual(result, Proposal("read_file", {"path": "hello.txt"}, "call_qwen"))

    def test_schedule_uses_selected_local_timezone(self):
        from app.routines import next_occurrence

        before = datetime(2026, 12, 7, 2, 29, tzinfo=UTC)
        self.assertEqual(next_occurrence("0 8 * * *", "Asia/Kolkata", before),
                         datetime(2026, 12, 7, 2, 30, tzinfo=UTC))

    def test_signed_webhook_cannot_replay_payload_under_a_different_event_id(self):
        from app.routines import webhook_signature, verify_webhook

        body = b'{"event":"test"}'
        signature = webhook_signature("test-secret", "delivery-1", body)
        self.assertTrue(verify_webhook("test-secret", "delivery-1", body, signature))
        self.assertFalse(verify_webhook("test-secret", "delivery-2", body, signature))
        self.assertFalse(verify_webhook("test-secret", "delivery-1", b"{}", signature))

    async def test_gemini_sends_the_original_thought_signature_back_with_tool_result(self):
        def respond(request):
            self.assertEqual(request.headers["x-goog-api-key"], "fixture-key")
            body = json.loads(request.content)
            call, result = body["contents"][-2:]
            self.assertEqual(call["parts"][0]["thoughtSignature"], "fixture-signature")
            self.assertIn("tool_output", result["parts"][0]["functionResponse"]["response"]["result"])
            return httpx.Response(200, text='data: {"candidates":[{"finishReason":"STOP","content":{"parts":[{"text":"Done."}]}}]}\n\n')

        async def emit(_text):
            pass

        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
            providers = Providers(client, Settings(gemini_api_key="fixture-key"))
            result = await providers.turn({
                "provider": "gemini", "model": "gemini-3.1-flash-lite", "role": "Assistant", "system_prompt": "Test",
                "prompt": "Read hello.txt", "history": [], "steps": [{
                    "name": "read_file", "provider_id": "", "requested_args": {"path": "hello.txt"},
                    "result": {"content": "tool_output"}, "provider_context": {"thoughtSignature": "fixture-signature"},
                }],
            }, emit)
        self.assertEqual(result, "Done.")
