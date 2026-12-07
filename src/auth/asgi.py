"""ASGI middleware: reject unauthenticated HTTP requests, expose the identity to tool code."""

import asyncio
from typing import Any

from auth.base import Authenticator
from auth.context import current_identity


class AuthMiddleware:
    def __init__(self, app: Any, authenticator: Authenticator, open_paths: set[str] | None = None):
        self.app = app
        self.auth = authenticator
        self.open_paths = open_paths or set()

    async def __call__(self, scope: dict, receive: Any, send: Any) -> None:
        if scope["type"] != "http" or scope.get("path") in self.open_paths:
            await self.app(scope, receive, send)
            return
        headers = {k.decode().lower(): v.decode() for k, v in scope.get("headers", [])}
        value = headers.get("authorization", "")
        token = value[7:] if value.lower().startswith("bearer ") else None
        identity = await asyncio.to_thread(self.auth.authenticate, token)
        if identity is None:
            body = b'{"error":"unauthorized"}'
            await send(
                {
                    "type": "http.response.start",
                    "status": 401,
                    "headers": [
                        (b"content-type", b"application/json"),
                        (b"content-length", str(len(body)).encode()),
                        (b"www-authenticate", b"Bearer"),
                    ],
                }
            )
            await send({"type": "http.response.body", "body": body})
            return
        reset = current_identity.set(identity)
        try:
            await self.app(scope, receive, send)
        finally:
            current_identity.reset(reset)
