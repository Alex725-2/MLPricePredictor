import asyncio
import json
import logging
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, ValidationError
from starlette.applications import Starlette
from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse, Response, StreamingResponse
from starlette.routing import Route
from starlette.types import Receive, Scope, Send

from .client import connect

log = logging.getLogger("uvicorn.error.mcp_demo.gateway")
BODY_LIMIT = 65536
EVENT_STREAM = "application/x-ndjson"
calls = asyncio.Semaphore(4)
agents = asyncio.Semaphore(1)
Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4000)]


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Call(Input):
    name: str = Field(min_length=1, max_length=80)
    arguments: dict[str, Any]


class Turn(Input):
    role: Literal["user", "assistant"]
    content: Text


class Chat(Input):
    message: Text
    history: list[Turn] = Field(default_factory=list, max_length=12)


def problem(status: int, detail: str) -> JSONResponse:
    return JSONResponse({"detail": detail}, status_code=status)


async def execute(action: str, data: Call | Chat | None, progress=None) -> dict:
    async with connect() as session:
        if action == "tools":
            return await session.tools()
        if isinstance(data, Call):
            return await session.call(data.name, data.arguments)
        if isinstance(data, Chat):
            from .agent import run_agent
            return await run_agent(data.message, [turn.model_dump() for turn in data.history], session, progress)
        raise ValueError("Invalid operation data")


async def wait_for_disconnect(request: Request) -> None:
    while (await request.receive())["type"] != "http.disconnect":
        pass


class ChatEventResponse(StreamingResponse):
    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        try:
            await super().__call__(scope, receive, send)
        finally:
            await self.body_iterator.aclose()


async def chat_events(data: Chat):
    def line(event: dict) -> bytes:
        return (json.dumps(event, ensure_ascii=False, separators=(",", ":"), allow_nan=False) + "\n").encode()

    if agents.locked():
        yield line({"kind": "error", "detail": "Service is busy"})
        return
    async with agents:
        events: asyncio.Queue[dict] = asyncio.Queue()

        def progress(event: dict) -> None:
            events.put_nowait({"kind": "progress", **event})

        async def produce() -> None:
            try:
                async with asyncio.timeout(650):
                    result = await execute("chat", data, progress)
                events.put_nowait({"kind": "result", "result": result})
            except TimeoutError:
                events.put_nowait({"kind": "error", "detail": "Request timed out"})
            except Exception as exc:
                log.warning("MCP event stream failed error=%s", type(exc).__name__)
                events.put_nowait({"kind": "error", "detail": "MCP service unavailable or returned an invalid response"})

        operation = asyncio.create_task(produce())
        try:
            while True:
                try:
                    event = await asyncio.wait_for(events.get(), timeout=5)
                except TimeoutError:
                    event = {"kind": "heartbeat"}
                yield line(event)
                if event["kind"] in ("result", "error"):
                    return
        finally:
            operation.cancel()
            await asyncio.gather(operation, return_exceptions=True)


async def handle(request: Request) -> Response:
    action = request.path_params["action"]
    if action not in ("tools", "call", "chat"):
        return problem(404, "Unknown operation")
    if request.method != ("GET" if action == "tools" else "POST"):
        return problem(405, "Invalid method")
    pool = agents if action == "chat" else calls
    if pool.locked():
        return problem(429, "Service is busy")
    async with pool:
        try:
            async with asyncio.timeout({"tools": 15, "call": 185, "chat": 650}[action]):
                data = None
                if action != "tools":
                    if request.headers.get("content-type", "").split(";")[0] != "application/json":
                        return problem(415, "Expected application/json")
                    body = bytearray()
                    async with asyncio.timeout(5):
                        async for chunk in request.stream():
                            if len(body) + len(chunk) > BODY_LIMIT:
                                return problem(413, "Request too large")
                            body.extend(chunk)
                    schema = Call if action == "call" else Chat
                    # Reject non-standard numeric values before sending JSON-RPC.
                    data = schema.model_validate_json(body)
                    json.dumps(data.model_dump(), allow_nan=False)
                if isinstance(data, Chat) and request.headers.get("accept") == EVENT_STREAM:
                    return ChatEventResponse(chat_events(data), media_type=EVENT_STREAM,
                                             headers={"Cache-Control": "no-store"})
                operation = asyncio.create_task(execute(action, data))
                disconnected = asyncio.create_task(wait_for_disconnect(request))
                try:
                    done, _ = await asyncio.wait((operation, disconnected), return_when=asyncio.FIRST_COMPLETED)
                    if operation in done:
                        return JSONResponse(operation.result())
                    return problem(499, "Client disconnected")
                finally:
                    for task in (operation, disconnected):
                        if not task.done():
                            task.cancel()
                    await asyncio.gather(operation, disconnected, return_exceptions=True)
        except (ValidationError, ValueError, RecursionError):
            return problem(422, "Invalid request data")
        except TimeoutError:
            return problem(504, "Request timed out")
        except Exception as exc:
            log.warning("MCP operation failed action=%s error=%s", action, type(exc).__name__)
            return problem(502, "MCP service unavailable or returned an invalid response")


app = Starlette(routes=[Route("/api/v1/mcp/{action}", handle, methods=["GET", "POST"])])
app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost"],
                   www_redirect=False)
