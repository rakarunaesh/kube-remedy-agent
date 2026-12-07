"""Client for the executor service. It signs each call with the approval secret."""

import json
import uuid
from collections.abc import Callable
from typing import Any, Protocol

import httpx2
from mcp.client import Client
from mcp.client.streamable_http import streamable_http_client

from adapters.mcp_k8s import _run
from auth.bearer import PerRequestBearer
from core.approval_token import sign
from core.grounding import action_hash


class Executor(Protocol):
    def patch_service_selector(
        self, namespace: str, service: str, selector: dict[str, str], expected: dict[str, str]
    ) -> dict[str, Any]: ...


class McpExecutor:
    def __init__(
        self,
        url: str,
        secret: str,
        token: "str | Callable[[], str | None] | None" = None,
        timeout: float = 30.0,
        http_client: httpx2.AsyncClient | None = None,
    ) -> None:
        self._url, self._secret, self._token = url, secret, token
        self._timeout, self._http = timeout, http_client

    def _client(self) -> httpx2.AsyncClient:
        """HTTP client that asks for the credential again on every request."""
        return self._http or httpx2.AsyncClient(
            auth=PerRequestBearer(self._token), timeout=self._timeout
        )

    def _transport(self) -> Any:
        return streamable_http_client(self._url, http_client=self._client())

    async def _acall(self, args: dict[str, Any]) -> dict[str, Any]:
        async with Client(self._transport()) as c:
            r = await c.call_tool("patch_service_selector", args)
        text = "".join(x.text for x in r.content if hasattr(x, "text"))
        try:
            out = json.loads(text)
        except json.JSONDecodeError:
            return {"ok": False, "error": "bad_response", "message": text[:200]}
        return out if isinstance(out, dict) else {"ok": False, "error": "bad_response"}

    def patch_service_selector(
        self, namespace: str, service: str, selector: dict[str, str], expected: dict[str, str]
    ) -> dict[str, Any]:
        params = {
            "namespace": namespace,
            "service": service,
            "selector": selector,
            "expected_selector": expected,
        }
        args = {**params, **sign(self._secret, action_hash(params), uuid.uuid4().hex)}
        try:
            return _run(self._acall(args))
        except Exception as e:  # noqa: BLE001
            return {
                "ok": False,
                "error": "executor_unavailable",
                "message": f"{type(e).__name__}: {e}",
            }
