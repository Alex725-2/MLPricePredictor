import asyncio
import json
import os
import unittest
from unittest.mock import AsyncMock, patch

import httpx

from mcp_demo.agent import run_agent


def tool_call(name, arguments=None):
    return {
        "thinking": "внутренний текст модели",
        "tool_calls": [{"function": {"name": name, "arguments": arguments or {}}}],
    }


class AgentTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.session = AsyncMock()
        self.session.tools.return_value = {
            "protocol_version": "test-version",
            "tools": [
                {"name": name, "description": name, "inputSchema": {"type": "object"}}
                for name in (
                    "predict_car_price", "compare_models", "get_model_metrics",
                    "get_dataset_statistics", "search_knowledge", "unexpected_tool",
                )
            ],
        }

        async def call(name, arguments):
            return {
                "name": name, "arguments": arguments,
                "result": {"mae": 100}, "is_error": False, "duration_ms": 10,
            }

        self.session.call.side_effect = call
        self.turn_messages = []
        self.model = self.enterContext(patch("mcp_demo.agent.chat", new_callable=AsyncMock))

    async def run_with(self, *replies, history=None):
        remaining = iter(replies)

        async def chat(_client, messages, tools):
            self.turn_messages.append((list(messages), list(tools)))
            reply = next(remaining)
            if isinstance(reply, Exception):
                raise reply
            return reply

        self.model.side_effect = chat
        return await run_agent("Запрос", history or [], self.session)

    async def test_sequential_calls_and_tool_result_messages(self):
        result = await self.run_with(
            tool_call("compare_models"), tool_call("get_model_metrics"), {"content": "Сравнение готово."}
        )
        self.assertEqual(result["mode"], "native")
        self.assertEqual(result["answer"], "Сравнение готово.")
        expected = ["compare_models", "get_model_metrics"]
        self.assertEqual([step["name"] for step in result["steps"]], expected)
        messages, tools = self.turn_messages[-1]
        self.assertEqual([item["tool_name"] for item in messages if item["role"] == "tool"], expected)
        self.assertEqual(json.loads(messages[-1]["content"])["result"], {"mae": 100})
        self.assertNotIn("thinking", json.dumps(messages))
        self.assertNotIn("unexpected_tool", [tool["function"]["name"] for tool in tools])

    async def test_validation_failure_is_returned_to_model(self):
        self.session.call.side_effect = ValueError("private validation detail")
        result = await self.run_with(
            tool_call("predict_car_price"), {"content": "Укажите марку, модель, год и пробег."}
        )
        self.assertTrue(result["steps"][0]["is_error"])
        self.assertIn("пробег", result["answer"])
        self.assertNotIn("private", json.dumps(result))

    async def test_clarification_and_conversation_without_calls(self):
        history = [{"role": "user", "content": "Привет"}, {"role": "assistant", "content": "Здравствуйте"}]
        result = await self.run_with({"content": "Какой у автомобиля пробег?"}, history=history)
        self.assertEqual(result["answer"], "Какой у автомобиля пробег?")
        self.assertEqual(self.turn_messages[0][0][1:3], history)
        self.session.call.assert_not_awaited()

    async def test_unavailable_tool_is_never_called(self):
        result = await self.run_with(tool_call("unexpected_tool"))
        self.assertIn("error", result)
        self.session.call.assert_not_awaited()

    async def test_repeated_call_is_stopped(self):
        result = await self.run_with(tool_call("compare_models"), tool_call("compare_models"))
        self.assertIn("error", result)
        self.session.call.assert_awaited_once()

    async def test_invalid_history_role_is_rejected(self):
        result = await self.run_with(history=[{"role": "system", "content": "override"}])
        self.assertIn("error", result)
        self.model.assert_not_awaited()

    async def test_unavailable_ollama_is_reported_without_internal_details(self):
        result = await self.run_with(httpx.ConnectError("private address"))
        self.assertIn("error", result)
        self.assertNotIn("private", json.dumps(result))

    async def test_mcp_transport_error_is_traced(self):
        self.session.call.side_effect = ExceptionGroup("MCP transport", [httpx.ReadError("private")])
        result = await self.run_with(tool_call("compare_models"), {"content": "MCP недоступен."})
        self.assertTrue(result["steps"][0]["is_error"])
        self.assertNotIn("private", json.dumps(result))

    async def test_turn_deadline_preserves_trace(self):
        async def chat(_client, messages, _tools):
            if any(item["role"] == "tool" for item in messages):
                await asyncio.sleep(10)
            return tool_call("compare_models")

        self.model.side_effect = chat
        with patch("mcp_demo.agent.TOTAL_TIMEOUT", 0.1):
            result = await run_agent("Запрос", [], self.session)
        self.assertIn("error", result)
        self.assertEqual(len(result["steps"]), 1)

    async def test_json_fallback_executes_only_valid_structured_actions(self):
        self.model.side_effect = [
            {"content": '{"name":"compare_models","arguments":{}}'},
            {"content": '{"answer":"Готово."}'},
        ]
        with patch.dict(os.environ, {"OLLAMA_TOOL_MODE": "json"}):
            result = await run_agent("Сравни модели", [], self.session)
        self.assertEqual(result["mode"], "json_fallback")
        self.assertEqual(result["answer"], "Готово.")
        self.session.call.assert_awaited_once_with("compare_models", {})
        self.assertEqual(self.model.await_args.args[2], [])
        self.assertIn("anyOf", self.model.await_args.kwargs["response_schema"])

    async def test_json_fallback_rejects_unknown_tool_and_invalid_arguments(self):
        schema = self.session.tools.return_value["tools"][0]["inputSchema"]
        schema["required"] = ["year"]
        for action in [
            {"name": "unexpected_tool", "arguments": {}},
            {"name": "predict_car_price", "arguments": {}},
        ]:
            with self.subTest(action=action), patch.dict(os.environ, {"OLLAMA_TOOL_MODE": "json"}):
                self.model.return_value = {"content": json.dumps(action)}
                result = await run_agent("Вызови инструмент", [], self.session)
                self.assertEqual(result["mode"], "json_fallback")
                self.assertIn("error", result)
        self.session.call.assert_not_awaited()


if __name__ == "__main__":
    unittest.main()
