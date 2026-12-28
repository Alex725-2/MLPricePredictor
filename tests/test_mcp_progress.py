import asyncio
import json
import unittest
from unittest.mock import patch

import httpx

from mcp_demo import gateway


class GatewayProgressTests(unittest.IsolatedAsyncioTestCase):
    async def test_streams_observable_events_and_keeps_json_contract(self):
        result = {"answer": "Итог", "steps": [], "mode": "native", "duration_ms": 8}

        async def execute(action, data, progress=None):
            self.assertEqual(action, "chat")
            self.assertEqual(data.message, "qa-private")
            if progress:
                progress({"phase": "model", "model_turn": 1})
                progress({"phase": "tool", "model_turn": 1, "name": "compare_models"})
                progress({"phase": "tool_result", "model_turn": 1, "name": "compare_models", "is_error": False})
                progress({"phase": "model", "model_turn": 2})
                progress({"phase": "answer", "model_turn": 2})
            return result

        transport = httpx.ASGITransport(app=gateway.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1") as client:
            path = "/api/v1/mcp/chat"
            headers = {"Accept": gateway.EVENT_STREAM}
            with patch.object(gateway, "execute", execute):
                stream = await client.post(path, headers=headers, json={"message": "qa-private"})
                plain = await client.post(path, json={"message": "qa-private"})
                invalid = await client.post(path, headers=headers, json={"message": ""})

        self.assertEqual(stream.status_code, 200)
        self.assertTrue(stream.headers["content-type"].startswith(gateway.EVENT_STREAM))
        self.assertNotIn("qa-private", stream.text)
        events = [json.loads(line) for line in stream.text.splitlines()]
        self.assertEqual(events, [
            {"kind": "progress", "phase": "model", "model_turn": 1},
            {"kind": "progress", "phase": "tool", "model_turn": 1, "name": "compare_models"},
            {"kind": "progress", "phase": "tool_result", "model_turn": 1,
             "name": "compare_models", "is_error": False},
            {"kind": "progress", "phase": "model", "model_turn": 2},
            {"kind": "progress", "phase": "answer", "model_turn": 2},
            {"kind": "result", "result": result},
        ])
        self.assertEqual(plain.status_code, 200)
        self.assertEqual(plain.json(), result)
        self.assertEqual(invalid.status_code, 422)
        self.assertTrue(invalid.headers["content-type"].startswith("application/json"))

    async def test_disconnect_cancels_stream_and_releases_slot(self):
        for scenario in ("waiting", "backpressure", "send_error"):
            with self.subTest(scenario=scenario):
                await self.check_disconnect(scenario)

    async def check_disconnect(self, scenario):
        progress_sent = asyncio.Event()
        cancelled = asyncio.Event()
        body_sent = False

        async def execute(action, data, progress):
            progress({"phase": "model", "model_turn": 1})
            try:
                await asyncio.Future()
            finally:
                cancelled.set()

        async def receive():
            nonlocal body_sent
            if not body_sent:
                body_sent = True
                return {"type": "http.request", "body": b'{"message":"qa"}'}
            await progress_sent.wait()
            return {"type": "http.disconnect"}

        async def send(event):
            if event["type"] == "http.response.body" and event.get("body"):
                self.assertEqual(json.loads(event["body"])["phase"], "model")
                progress_sent.set()
                if scenario == "backpressure":
                    await asyncio.Future()
                if scenario == "send_error":
                    raise OSError("Client disconnected")

        scope = {
            "type": "http", "method": "POST", "path": "/api/v1/mcp/chat",
            "asgi": {"spec_version": "2.4" if scenario == "send_error" else "2.3"},
            "headers": [(b"host", b"127.0.0.1"), (b"content-type", b"application/json"),
                        (b"accept", gateway.EVENT_STREAM.encode())],
        }
        pool = asyncio.Semaphore(1)
        with patch.object(gateway, "execute", execute), patch.object(gateway, "agents", pool):
            operation = asyncio.wait_for(gateway.app(scope, receive, send), 2)
            if scenario == "send_error":
                from starlette.requests import ClientDisconnect
                with self.assertRaises(ClientDisconnect):
                    await operation
            else:
                await operation
            await asyncio.wait_for(cancelled.wait(), 2)
            await asyncio.wait_for(pool.acquire(), 2)
            pool.release()


if __name__ == "__main__":
    unittest.main()
