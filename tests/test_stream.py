import unittest
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

from fastapi import HTTPException
from app.main import stream


class StreamTests(unittest.IsolatedAsyncioTestCase):
    async def test_catch_up_follows_last_page_and_preserves_large_cursor(self):
        bot = uuid4()
        request = MagicMock()
        cursor = 2**53 + 1
        request.headers = {"Last-Event-ID": str(cursor)}
        request.is_disconnected = AsyncMock(return_value=False)
        rows = [{"id": cursor + i, "kind": "token", "payload": {}} for i in range(1, 102)]
        with patch("app.main.one", AsyncMock(return_value={"id": bot})), \
                patch("app.main.many", AsyncMock(side_effect=[rows[:100], rows[100:]])) as query:
            response = await stream(bot, request, after=1)
            frames = response.body_iterator
            self.assertIn("retry:", await anext(frames))
            for row in rows:
                self.assertTrue((await anext(frames)).startswith(f"id: {row['id']}\n"))
            self.assertEqual("event: stream_ready\ndata: {}\n\n", await anext(frames))
            self.assertEqual([call.kwargs["cursor"] for call in query.await_args_list], [cursor, cursor + 100])
            await frames.aclose()

    async def test_invalid_header(self):
        for value in ("bad", str(2**63)):
            request = MagicMock()
            request.headers = {"Last-Event-ID": value}
            with self.assertRaises(HTTPException) as error:
                await stream(uuid4(), request, after=0)
            self.assertEqual(error.exception.status_code, 422)
