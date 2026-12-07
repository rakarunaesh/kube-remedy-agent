"""Attach a bearer credential to EVERY outgoing HTTP request, asking the provider each time.

An MCP call is several HTTP requests (initialize, the tool call, close). Reading the token once per
connection would reuse one token for all of them and for as long as the connection lives. With a SPIFFE
provider this asks SPIRE per request, so each request carries a current JWT-SVID (SPIRE caches and
rotates them, so it is cheap). If the provider gives nothing the request goes out without credentials and
the server refuses it: a missing identity never falls back to something weaker.
"""

import asyncio
from collections.abc import AsyncGenerator, Callable, Generator

import httpx2

TokenSource = "str | Callable[[], str | None] | None"


class PerRequestBearer(httpx2.Auth):
    def __init__(self, token: "str | Callable[[], str | None] | None") -> None:
        self._token = token

    def _current(self) -> str | None:
        return self._token() if callable(self._token) else self._token

    def _apply(self, request: httpx2.Request, token: str | None) -> httpx2.Request:
        request.headers.pop("Authorization", None)
        if token:
            request.headers["Authorization"] = f"Bearer {token}"
        return request

    def auth_flow(
        self, request: httpx2.Request
    ) -> Generator[httpx2.Request, httpx2.Response, None]:
        yield self._apply(request, self._current())

    async def async_auth_flow(
        self, request: httpx2.Request
    ) -> AsyncGenerator[httpx2.Request, httpx2.Response]:
        # The provider may talk to a local socket: keep it off the event loop.
        yield self._apply(request, await asyncio.to_thread(self._current))
