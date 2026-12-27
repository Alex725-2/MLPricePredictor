import os
from contextlib import asynccontextmanager
from datetime import timedelta
from time import perf_counter
from typing import Any

import httpx
from jsonschema import Draft202012Validator
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

TOOL_NAMES = frozenset({
    "predict_car_price", "get_model_metrics", "compare_models",
    "get_dataset_statistics", "search_knowledge",
})


class DemoSession:
    def __init__(self, session: ClientSession, protocol_version: str):
        self.session = session
        self.protocol_version = protocol_version
        self.catalog: list[dict[str, Any]] | None = None

    async def tools(self) -> dict[str, Any]:
        if self.catalog is None:
            result = await self.session.list_tools()
            self.catalog = [
                {"name": tool.name, "description": tool.description or "", "inputSchema": tool.inputSchema}
                for tool in result.tools if tool.name in TOOL_NAMES
            ]
        return {"tools": self.catalog, "protocol_version": self.protocol_version}

    async def call(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        start = perf_counter()
        catalog = (await self.tools())["tools"]
        tool = next((entry for entry in catalog if entry["name"] == name), None)
        error = False
        if tool is None:
            error, data = True, {"detail": "Tool is not available"}
        else:
            schema = {**tool["inputSchema"], "additionalProperties": False}
            validation = next(Draft202012Validator(schema).iter_errors(arguments), None)
            if validation is not None:
                missing = [key for key in schema.get("required", []) if key not in arguments]
                error, data = True, {"detail": "Invalid tool arguments", "missing": missing}
            else:
                result = await self.session.call_tool(name, arguments=arguments,
                                                      read_timeout_seconds=timedelta(seconds=170))
                error = result.isError
                data = result.structuredContent
                if data is None:
                    data = [block.model_dump(mode="json") for block in result.content if block.type == "text"]
        return {"name": name, "arguments": arguments, "result": data, "is_error": error,
                "duration_ms": round((perf_counter() - start) * 1000)}


@asynccontextmanager
async def connect(url: str | None = None):
    endpoint = url or os.getenv("MCP_URL", "http://127.0.0.1:8010/mcp")
    timeout = httpx.Timeout(175, connect=5)
    async with httpx.AsyncClient(timeout=timeout, trust_env=False) as http:
        async with streamable_http_client(endpoint, http_client=http) as (read, write, _):
            async with ClientSession(read, write, read_timeout_seconds=timedelta(seconds=12)) as session:
                initialized = await session.initialize()
                yield DemoSession(session, initialized.protocolVersion)
