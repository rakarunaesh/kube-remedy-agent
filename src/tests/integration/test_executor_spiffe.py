"""The executor behind SPIFFE JWT-SVID auth, over real HTTP.

Three callers, all with validly signed SVIDs from the same trust domain:
the agent (granted the critical tool), a developer (authenticated but not granted) and a stranger from another
trust domain (not even authenticated). Only the agent may patch, and every attempt leaves an audit record.
"""

import json
import socket
import threading
import time

import jwt
import pytest
import uvicorn
from cryptography.hazmat.primitives.asymmetric import rsa

from adapters.executor_client import McpExecutor
from auth.spiffe import SpiffeJwtAuth
from gateway.audit import MemorySink
from gateway.policy import Policy
from mcp_server.k8s.executor import ServiceExecutor
from mcp_server.k8s.executor_server import build_executor_app, build_executor_server

TD, AUD = "example.org", "kubeops-executor"
AGENT = f"spiffe://{TD}/ns/kubeops/sa/kubeops-agent"
DEV = f"spiffe://{TD}/ns/dev/sa/alice"
STRANGER = "spiffe://evil.org/ns/kubeops/sa/kubeops-agent"

KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
JWK = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(KEY.public_key()))
JWK.update(kid="k1", use="jwt-svid")


def svid(sub):
    claims = {"sub": sub, "aud": AUD, "exp": int(time.time()) + 300}
    return jwt.encode(claims, KEY, algorithm="RS256", headers={"kid": "k1"})


POLICY = Policy(
    identities={
        f"spiffe://{TD}/ns/dev/sa/*": {"get_pod"}
    },  # developers are known, with read-only grants
    never_allow={"get_secret"},
    critical_tools={"patch_service_selector"},
    critical_grants={AGENT: {"patch_service_selector"}},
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
    app = build_executor_app(
        build_executor_server(ex, POLICY, sink), SpiffeJwtAuth(TD, AUD, {"keys": [JWK]})
    )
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


ARGS = ("boutique-lab", "web", {"app": "web"}, {"app": "wbe"})


def test_the_agent_spiffe_id_may_patch_and_is_audited_by_that_id(executor):
    url, kubectl, sink = executor
    out = McpExecutor(url, "s3cret", svid(AGENT), 15).patch_service_selector(*ARGS)
    assert out["ok"] is True and len(kubectl.patches) == 1
    rec = [
        r
        for r in sink.records
        if r["tool"] == "patch_service_selector" and r["event"] == "decision"
    ][-1]
    assert rec["identity"] == AGENT and rec["decision"] == "allow"


def test_a_developer_with_a_valid_svid_is_authenticated_but_denied_the_critical_tool(executor):
    url, kubectl, sink = executor
    out = McpExecutor(url, "s3cret", svid(DEV), 15).patch_service_selector(*ARGS)
    assert out["error"] == "denied" and "critical" in out["message"]
    assert kubectl.patches == []
    rec = [
        r
        for r in sink.records
        if r["tool"] == "patch_service_selector" and r["event"] == "decision"
    ][-1]
    assert rec["identity"] == DEV and rec["decision"] == "deny"


def test_an_svid_from_another_trust_domain_never_gets_in(executor):
    url, kubectl, sink = executor
    out = McpExecutor(url, "s3cret", svid(STRANGER), 15).patch_service_selector(*ARGS)
    assert out["error"] == "executor_unavailable"  # HTTP 401: it never reached the gateway
    assert kubectl.patches == [] and not [r for r in sink.records if r["identity"] == STRANGER]


def test_even_the_granted_agent_still_needs_the_signed_approval(executor):
    url, kubectl, _ = executor
    out = McpExecutor(url, "wrong-secret", svid(AGENT), 15).patch_service_selector(*ARGS)
    assert out["error"] == "unauthorized" and kubectl.patches == []
