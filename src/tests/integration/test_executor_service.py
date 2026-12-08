"""Agent -> executor service over real HTTP: identity, policy and signed approval all enforced."""

import json
import socket
import threading
import time

import pytest
import uvicorn

from adapters.executor_client import McpExecutor
from auth.base import StaticTokenAuth
from gateway.audit import MemorySink
from gateway.policy import Policy
from mcp_server.k8s.executor import ServiceExecutor
from mcp_server.k8s.executor_server import (
    DEFAULT_POLICY,
    build_executor_app,
    build_executor_server,
)


class Kubectl:
    def __init__(self):
        self.patches = []

    def __call__(self, args):
        if args[0] == "get":
            return json.dumps({"spec": {"selector": {"app": "wbe"}}})
        self.patches.append(args)
        return "ok"


@pytest.fixture
def executor():
    kubectl, sink = Kubectl(), MemorySink()
    ex = ServiceExecutor("s3cret", kubectl, {"boutique-lab"})
    server = build_executor_server(ex, Policy.load(DEFAULT_POLICY), sink)
    auth = StaticTokenAuth({"agent-tok": "kubeops-agent", "mcp-tok": "kubeops-mcp"})
    app = build_executor_app(server, auth)
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    srv = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error"))
    t = threading.Thread(target=srv.run, daemon=True)
    t.start()
    deadline = time.time() + 10
    while not srv.started and time.time() < deadline:
        time.sleep(0.05)
    assert srv.started
    yield f"http://127.0.0.1:{port}/mcp", kubectl, sink
    srv.should_exit = True
    t.join(timeout=5)


def test_agent_can_patch_with_a_valid_signed_approval(executor):
    url, kubectl, sink = executor
    out = McpExecutor(url, "s3cret", "agent-tok", 15).patch_service_selector(
        "boutique-lab", "web", {"app": "web"}, {"app": "wbe"}
    )
    assert out["ok"] is True and len(kubectl.patches) == 1
    rec = [
        r
        for r in sink.records
        if r["tool"] == "patch_service_selector" and r["event"] == "decision"
    ][-1]
    assert rec["identity"] == "kubeops-agent" and rec["decision"] == "allow"


def test_wrong_secret_other_identity_and_no_token_are_refused(executor):
    url, kubectl, _ = executor
    args = ("boutique-lab", "web", {"app": "web"}, {"app": "wbe"})
    assert (
        McpExecutor(url, "wrong", "agent-tok", 15).patch_service_selector(*args)["error"]
        == "unauthorized"
    )
    # a valid caller with a different identity: the gateway denies the tool
    denied = McpExecutor(url, "s3cret", "mcp-tok", 15).patch_service_selector(*args)
    assert denied["error"] == "denied"
    # no token: the HTTP layer rejects the call
    assert (
        McpExecutor(url, "s3cret", None, 15).patch_service_selector(*args)["error"]
        == "executor_unavailable"
    )
    assert kubectl.patches == []
