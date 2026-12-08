"""Agent -> MCP over real HTTP -> fake kubectl: the evidence path with the two services split.

A real uvicorn server runs on a free local port (no cluster, no database). Proves that the
collector gets evidence through MCP with identity and audit, and that an unauthorised or missing
MCP server degrades to failed evidence instead of crashing the investigation.
"""

import socket
import threading
import time

import pytest
import uvicorn

from adapters.mcp_k8s import McpK8sReader
from auth.base import StaticTokenAuth
from core.collector import make_collect
from core.triage import load_playbooks
from gateway.audit import MemorySink
from gateway.policy import Policy
from mcp_server.k8s.server import TOOL_NAMES, build_app, build_server
from mcp_server.k8s.tools import K8sTools
from tests.fakes import Fake

BOOKS = load_playbooks()
ALERT = {"labels": {"alertname": "ServiceNoEndpoints", "namespace": "shop", "service": "web"}}
STATE = {"incident_id": "inc-1", "playbook": "service_no_endpoints", "alert": ALERT}


@pytest.fixture
def mcp():
    sink, kubectl = MemorySink(), Fake()
    policy = Policy({"kubeops-agent": set(TOOL_NAMES)}, set())
    server = build_server(K8sTools(kubectl, {"shop"}), policy, sink)
    app = build_app(server, StaticTokenAuth({"good-token": "kubeops-agent"}))
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    srv = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error"))
    t = threading.Thread(target=srv.run, daemon=True)
    t.start()
    deadline = time.time() + 10
    while not srv.started and time.time() < deadline:
        time.sleep(0.05)
    assert srv.started, "test MCP server did not start"
    yield f"http://127.0.0.1:{port}/mcp", sink, kubectl
    srv.should_exit = True
    t.join(timeout=5)


def test_collector_gets_evidence_through_mcp_with_identity_and_audit(mcp):
    url, sink, kubectl = mcp
    reader = McpK8sReader(url, token="good-token", timeout=15)
    assert reader.missing_tools() == set()
    ev = make_collect(reader, BOOKS)(STATE)
    assert [e["source"] for e in ev] == ["service", "endpoints", "pods", "networkpolicies"]
    assert not any(e["error"] for e in ev)
    assert '"selector"' in ev[0]["summary"]
    calls = [
        r
        for r in sink.records
        if r["event"] == "decision" and r["tool"] in {"get_service", "list_endpointslices"}
    ]
    assert {r["identity"] for r in calls} == {"kubeops-agent"}
    assert all(r["decision"] == "allow" for r in calls)
    assert all(c[0] == "get" for c in kubectl.calls)  # only read verbs ever reached kubectl


def test_wrong_token_gives_failed_evidence_and_nothing_reaches_the_cluster(mcp):
    url, sink, kubectl = mcp
    ev = make_collect(McpK8sReader(url, token="wrong", timeout=15), BOOKS)(STATE)
    assert len(ev) == 4 and all(e["error"] for e in ev)  # degraded, not crashed
    assert kubectl.calls == [] and sink.records == []


def test_namespace_outside_the_allowlist_is_failed_evidence(mcp):
    url, _, kubectl = mcp
    alert = {"labels": {**ALERT["labels"], "namespace": "kube-system"}}
    ev = make_collect(McpK8sReader(url, token="good-token", timeout=15), BOOKS)(
        {**STATE, "alert": alert}
    )
    assert all(e["error"] and "forbidden" in e["summary"] for e in ev)
    assert kubectl.calls == []


def test_mcp_server_down_is_failed_evidence_not_a_crash():
    ev = make_collect(McpK8sReader("http://127.0.0.1:9/mcp", token="x", timeout=3), BOOKS)(STATE)
    assert len(ev) == 4 and all(e["error"] for e in ev)
