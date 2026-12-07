"""The MCP server calls the Kubernetes API AS the verified caller (SPIFFE ID), never as its own account."""

import json
import subprocess

import pytest

from auth.context import current_identity
from gateway.audit import MemorySink
from gateway.middleware import guard
from mcp_server.k8s.common import ImpersonationRefused, impersonation_flags, make_kubectl
from mcp_server.k8s.tools import K8sTools

AGENT = "spiffe://kubeops.local/ns/kubeops/sa/kubeops-agent"


@pytest.fixture
def ran(monkeypatch):
    calls = []

    def fake_run(cmd, **kw):
        calls.append(cmd)
        return subprocess.CompletedProcess(cmd, 0, stdout='{"items": []}', stderr="")

    monkeypatch.setattr(subprocess, "run", fake_run)
    return calls


def as_identity(identity):
    return current_identity.set(identity)


def test_calls_are_made_as_the_callers_spiffe_id(ran):
    tok = as_identity(AGENT)
    try:
        make_kubectl(impersonate=True)(["get", "pods", "-n", "lab"])
    finally:
        current_identity.reset(tok)
    cmd = ran[0]
    assert cmd[cmd.index("--as") + 1] == AGENT
    assert cmd[cmd.index("--as-group") + 1] == "system:authenticated"
    assert cmd.index("--as") < cmd.index("get")  # a global flag, before the verb


@pytest.mark.parametrize(
    "identity", [None, "", "kubeops-agent", "http://x/y", "spiffe://td", "system:masters"]
)
def test_without_a_verified_spiffe_id_nothing_runs_as_the_server(ran, identity):
    tok = as_identity(identity)
    try:
        with pytest.raises(ImpersonationRefused):
            make_kubectl(impersonate=True)(["get", "pods", "-n", "lab"])
    finally:
        current_identity.reset(tok)
    assert ran == []  # never fell back to the server's own credentials


def test_an_identity_cannot_smuggle_extra_flags_or_groups():
    for evil in (
        f"{AGENT} --as-group=system:masters",
        f"{AGENT}\n--as=admin",
        "spiffe://td/a b",
        "spiffe://td/a;rm",
    ):
        with pytest.raises(ImpersonationRefused):
            impersonation_flags(evil)


def test_impersonation_off_changes_nothing(ran):
    make_kubectl()(["get", "pods", "-n", "lab"])
    assert "--as" not in ran[0]


def test_write_verbs_are_still_refused_when_impersonating(ran):
    tok = as_identity(AGENT)
    try:
        with pytest.raises(ValueError, match="read-only"):
            make_kubectl(impersonate=True)(["delete", "pod", "x"])
    finally:
        current_identity.reset(tok)
    assert ran == []


def test_through_the_gateway_a_missing_identity_is_a_structured_forbidden(ran):
    tools = K8sTools(make_kubectl(impersonate=True), allowed_namespaces={"lab"})
    fn = guard(tools.list_pods, None, MemorySink())
    out = json.loads(fn("lab"))
    assert out["error"] == "forbidden" and ran == []


def test_a_kubernetes_rbac_denial_for_the_identity_is_reported_as_forbidden(monkeypatch):
    def deny(cmd, **kw):
        return subprocess.CompletedProcess(
            cmd,
            1,
            stdout="",
            stderr=f'Error from server (Forbidden): pods is forbidden: User "{AGENT}" cannot list',
        )

    monkeypatch.setattr(subprocess, "run", deny)
    tools = K8sTools(make_kubectl(impersonate=True), allowed_namespaces={"lab"})
    tok = as_identity(AGENT)
    try:
        out = json.loads(guard(tools.list_pods, None, MemorySink())("lab"))
    finally:
        current_identity.reset(tok)
    assert out["error"] == "forbidden" and "cannot list" in out["message"]


def test_server_main_refuses_impersonation_without_spiffe_auth(monkeypatch):
    from mcp_server.k8s import server

    monkeypatch.setenv("MCP_IMPERSONATE", "1")
    monkeypatch.setenv("MCP_AUTH", "tokenreview")
    with pytest.raises(RuntimeError, match="MCP_AUTH=spiffe"):
        server.main()
