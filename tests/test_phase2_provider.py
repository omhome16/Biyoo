import json
import unittest
from collections.abc import Iterable

import httpx

from app.config import Settings
from app.providers import Proposal, ProviderError, Providers


def event(delta: dict, finish: str | None = None) -> dict:
    return {"choices": [{"delta": delta, "finish_reason": finish}]}


class ProviderStreamTests(unittest.IsolatedAsyncioTestCase):
    async def turn(self, events: Iterable[dict], *, finished: bool = True):
        wire = ": processing\n\n" + "".join(f"data: {json.dumps(chunk)}\n\n" for chunk in events)
        if finished:
            wire += "data: [DONE]\n\n"

        def respond(request: httpx.Request):
            body = json.loads(request.content)
            self.assertTrue(body["stream"])
            self.assertFalse(body["parallel_tool_calls"])
            self.assertIn("mock_external_send", [tool["function"]["name"] for tool in body["tools"]])
            return httpx.Response(200, text=wire, headers={"Content-Type": "text/event-stream"})

        chunks = []

        async def emit(text: str):
            chunks.append(text)

        state = {"provider": "openrouter", "model": "test-model", "role": "Test", "system_prompt": "Test",
                 "history": [], "prompt": "Read the example", "steps": []}
        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
            provider = Providers(client, Settings(openrouter_api_key="test-key"))
            result = await provider.turn(state, emit)
        return result, chunks

    async def test_reassembles_fragmented_tool_arguments(self):
        result, chunks = await self.turn([
            event({"tool_calls": [{"index": 0, "id": "tool-1", "function": {
                "name": "read_file", "arguments": '{"path":'
            }}]}),
            event({"tool_calls": [{"index": 0, "function": {"arguments": '"hello.txt"}'}}]}),
            event({}, "tool_calls"),
        ])
        self.assertEqual(result, Proposal("read_file", {"path": "hello.txt"}, "tool-1"))
        self.assertEqual(chunks, [])

    async def test_streams_text_and_returns_complete_answer(self):
        result, chunks = await self.turn([event({"content": "Saved "}), event({"content": "the file."}), event({}, "stop")])
        self.assertEqual(result, "Saved the file.")
        self.assertEqual("".join(chunks), result)

    async def test_incomplete_stream_cannot_propose_a_tool(self):
        with self.assertRaisesRegex(ProviderError, "before it finished"):
            await self.turn([event({"tool_calls": [{"index": 0, "id": "tool-1", "function": {
                "name": "read_file", "arguments": '{"path":"hello.txt"}'
            }}]})], finished=False)


if __name__ == "__main__":
    unittest.main()
