"""ASGI request limits shared by the internal HTTP applications."""

import asyncio

from starlette.responses import JSONResponse


class BodyLimit:
    def __init__(self, app, limit: int = 65536, seconds: int = 5):
        self.app = app
        self.limit = limit
        self.seconds = seconds

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["method"] != "POST":
            await self.app(scope, receive, send)
            return

        body = bytearray()
        try:
            async with asyncio.timeout(self.seconds):
                while True:
                    event = await receive()
                    if event["type"] == "http.disconnect":
                        return
                    chunk = event.get("body", b"")
                    if len(body) + len(chunk) > self.limit:
                        await JSONResponse({"detail": "Request too large"}, 413)(scope, receive, send)
                        return
                    body.extend(chunk)
                    if not event.get("more_body", False):
                        break
        except TimeoutError:
            await JSONResponse({"detail": "Request body timed out"}, 408)(scope, receive, send)
            return

        async def replay():
            nonlocal body
            if body is not None:
                event = {"type": "http.request", "body": bytes(body), "more_body": False}
                body = None
                return event
            return await receive()

        await self.app(scope, replay, send)
