import asyncio
import os
import unittest
from unittest.mock import patch

import httpx
from mcp.server.fastmcp.exceptions import ToolError

from mcp_demo import gateway, server
from mcp_demo.client import connect

VEHICLE = {"manufacturer": "toyota", "model": "camry", "year": 2018, "odometer": 75000}
TOOL_NAMES = {"predict_car_price", "get_model_metrics", "compare_models",
              "get_dataset_statistics", "search_knowledge"}


class UpstreamFailureTests(unittest.IsolatedAsyncioTestCase):
    async def test_unavailable_ml_and_rag(self):
        def unavailable(request):
            raise httpx.ConnectError("private connection details", request=request)

        client = httpx.AsyncClient(transport=httpx.MockTransport(unavailable))
        with patch.object(server.httpx, "AsyncClient", return_value=client):
            with self.assertRaisesRegex(ToolError, "^ML API: unavailable$"):
                await server.get_model_metrics()
        client = httpx.AsyncClient(transport=httpx.MockTransport(unavailable))
        with patch.object(server.httpx, "AsyncClient", return_value=client):
            with self.assertRaisesRegex(ToolError, "^RagService: unavailable$"):
                await server.search_knowledge("CatBoost")

    async def test_upstream_timeout(self):
        async def timeout(request):
            raise httpx.ReadTimeout("private connection details", request=request)

        client = httpx.AsyncClient(transport=httpx.MockTransport(timeout))
        with patch.object(server.httpx, "AsyncClient", return_value=client):
            with self.assertRaisesRegex(ToolError, "^ML API: request timed out$"):
                await server.get_dataset_statistics()


class GatewayTests(unittest.IsolatedAsyncioTestCase):
    async def test_disconnect_cancels_running_operation(self):
        started = asyncio.Event()
        cancelled = asyncio.Event()
        events = []

        async def running(action, data):
            started.set()
            try:
                await asyncio.Future()
            finally:
                cancelled.set()

        async def receive():
            await started.wait()
            return {"type": "http.disconnect"}

        async def send(event):
            events.append(event)

        scope = {"type": "http", "method": "GET", "path": "/api/v1/mcp/tools",
                 "headers": [(b"host", b"127.0.0.1")]}
        with patch.object(gateway, "execute", running):
            await asyncio.wait_for(gateway.app(scope, receive, send), 2)
        self.assertTrue(cancelled.is_set())
        self.assertEqual(events[0]["status"], 499)

    async def test_unavailable_mcp_server(self):
        def unavailable():
            raise httpx.ConnectError("private connection details")

        transport = httpx.ASGITransport(app=gateway.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1") as client:
            with patch.object(gateway, "connect", unavailable):
                response = await client.get("/api/v1/mcp/tools")
        self.assertEqual(response.status_code, 502)
        self.assertNotIn("private connection", response.text)

    async def test_gateway_request_limits(self):
        transport = httpx.ASGITransport(app=gateway.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1") as client:
            path = "/api/v1/mcp/chat"
            for payload, expected in (({"message": " "}, 422), ({"message": "a" * 70000}, 413)):
                with self.subTest(status=expected):
                    response = await client.post(path, json=payload)
                    self.assertEqual(response.status_code, expected)


@unittest.skipUnless(os.getenv("MCP_TEST_LIVE") == "1", "Требуются локальные MCP и ML API")
class RealProtocolTests(unittest.IsolatedAsyncioTestCase):
    async def test_initialize_list_validation_and_close(self):
        endpoint = os.getenv("MCP_URL", "http://127.0.0.1:8010/mcp")
        async with httpx.AsyncClient(trust_env=False, timeout=5) as client:
            health = await client.get(httpx.URL(endpoint).copy_with(path="/health"))
            self.assertEqual(health.status_code, 200)
            self.assertEqual(health.json(), {"status": "ok"})
            oversized = await client.post(endpoint, content=b" " * 65537)
            self.assertEqual(oversized.status_code, 413)
        async with connect() as mcp:
            catalog = await mcp.tools()
            self.assertRegex(catalog["protocol_version"], r"^\d{4}-\d{2}-\d{2}$")
            tools = {tool["name"]: tool for tool in catalog["tools"]}
            self.assertEqual(set(tools), TOOL_NAMES)
            self.assertEqual(set(tools["predict_car_price"]["inputSchema"]["required"]), set(VEHICLE))
            self.assertTrue(all(tool["description"] for tool in tools.values()))

            invalid = await mcp.call("predict_car_price", {"year": 2018})
            self.assertTrue(invalid["is_error"])
            raw_result = await mcp.session.call_tool("predict_car_price", {**VEHICLE, "year": 1900})
            self.assertTrue(raw_result.isError)
            self.assertTrue((await mcp.call("unknown_tool", {}))["is_error"])

        async with connect() as new_session:
            self.assertEqual(len((await new_session.tools())["tools"]), 5)

    async def test_real_ml_tools(self):
        async with connect() as mcp:
            for name, args in (
                ("predict_car_price", VEHICLE),
                ("get_model_metrics", {}),
                ("compare_models", {}),
                ("get_dataset_statistics", {}),
            ):
                with self.subTest(tool=name):
                    call = await mcp.call(name, args)
                    self.assertFalse(call["is_error"], call["result"])
                    result = call["result"]
                    if name == "predict_car_price":
                        self.assertEqual(result["currency"], "USD")
                        self.assertTrue(any(row["is_valid"] for row in result["predictions"]))
                    elif name == "get_model_metrics":
                        self.assertEqual(result["primary_model"], "catboost")
                        self.assertGreater(result["rows"]["test"], 0)
                    elif name == "compare_models":
                        self.assertGreaterEqual(len(result["comparison"]["test_mae_ranking"]), 2)
                    elif name == "get_dataset_statistics":
                        self.assertEqual(result["dataset"]["total_rows"], 254375)

    @unittest.skipUnless(os.getenv("MCP_TEST_RAG") == "1", "Требуются RagService, Qdrant и Ollama")
    async def test_real_rag_search(self):
        async with connect() as mcp:
            call = await mcp.call("search_knowledge", {"question": "What is CatBoost?", "language": "en"})
            self.assertFalse(call["is_error"], call["result"])
            fragments = call["result"]["fragments"]
            self.assertTrue(fragments)
            for item in fragments:
                self.assertTrue(item["title"])
                self.assertTrue(item["text"])
                self.assertTrue(item["chunk_id"])


if __name__ == "__main__":
    unittest.main()
