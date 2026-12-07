"""Agent -> MCP over streamable HTTP with bearer auth, driven in-process through the real ASGI app."""

import asyncio
import json
from typing import Any, cast

import httpx2
import pytest

from adapters.mcp_k8s import ALLOWED_TOOLS, McpK8sReader, McpUnavailable, ToolCallError
from auth.base import StaticTokenAuth
from gateway.audit import MemorySink
from gateway.policy import Policy
from mcp_server.k8s.server import TOOL_NAMES, build_server
from mcp_server.k8s.tools import K8sTools
from tests.fakes import Fake

POLICY = Policy({"kubeops-agent": set(TOOL_NAMES)}, set())


class Harness:
    """Runs the ASGI app (lifespan included) and gives readers an HTTP client bound to it."""

    def __init__(self, token: str | None, auth_tokens: str = "good=kubeops-agent"):
        self.sink = MemorySink()
        self.kubectl = Fake()
        server = build_server(K8sTools(self.kubectl, {"shop"}), POLICY, self.sink)
        from auth.asgi import AuthMiddleware

        self.inner = server.streamable_http_app()
        self.app = AuthMiddleware(self.inner, StaticTokenAuth.from_env_string(auth_tokens))
        self.token = token

    def client(self) -> httpx2.AsyncClient:
        return httpx2.AsyncClient(
            transport=httpx2.ASGITransport(app=cast(Any, self.app)),
            base_url="http://localhost:8080",
            headers={"Authorization": f"Bearer {self.token}"} if self.token else {},
        )


def run(harness: Harness, fn):
    async def go():
        async with harness.inner.router.lifespan_context(harness.inner):
            reader = McpK8sReader(
                "http://localhost:8080/mcp", http_client=harness.client(), timeout=10
            )
            return await fn(reader)

    return asyncio.run(go())


def test_reader_calls_tools_through_http_with_identity_and_audit():
    h = Harness("good")

    async def go(r):
        return (
            json.loads(await r._acall("get_service", {"namespace": "shop", "name": "web"})),
            await r._adiscover(),
        )

    svc, tools = run(h, go)
    assert svc["selector"] == {"app": "web"}
    assert tools == set(TOOL_NAMES) and ALLOWED_TOOLS == set(TOOL_NAMES)
    rec = [x for x in h.sink.records if x["tool"] == "get_service"]
    assert rec and rec[0]["identity"] == "kubeops-agent" and rec[0]["decision"] == "allow"


def test_missing_or_wrong_token_is_unavailable_and_never_reaches_kubectl():
    for token in (None, "bad"):
        h = Harness(token)

        async def go(r):
            with pytest.raises(McpUnavailable):
                await r._acall("get_service", {"namespace": "shop", "name": "web"})

        run(h, go)
        assert h.kubectl.calls == [] and h.sink.records == []


def test_server_side_error_becomes_tool_call_error_and_unlisted_tool_refused():
    h = Harness("good")

    async def go(r):
        with pytest.raises(ToolCallError) as e:
            await r._acall("get_service", {"namespace": "kube-system", "name": "web"})
        assert e.value.kind == "forbidden"
        with pytest.raises(ToolCallError) as e2:
            await r._acall("get_service", {"namespace": "shop", "name": "notfound"})
        assert e2.value.kind == "not_found"
        with pytest.raises(ValueError, match="allowlist"):
            await r._acall("delete_pod", {"namespace": "shop", "name": "x"})

    run(h, go)


def test_connection_failure_is_a_structured_exception_not_a_hang():
    reader = McpK8sReader("http://127.0.0.1:9/mcp", token="x", timeout=3)
    with pytest.raises(McpUnavailable):
        reader.get_service("shop", "web")
    with pytest.raises(McpUnavailable):
        reader.missing_tools()
