"""Day 3-4 tools (network, storage, scheduling), the namespace allowlist, gateway, auth, MCP client."""

import asyncio
import json

import pytest
from mcp.client import Client

from auth.base import FakeAuth, StaticTokenAuth
from auth.context import current_identity
from gateway.audit import MemorySink
from gateway.policy import Policy
from mcp_server.k8s.server import TOOL_NAMES, build_server
from mcp_server.k8s.tools import K8sTools
from tests.fakes import Fake


def tools(**kw):
    k = Fake()
    return K8sTools(k, **kw), k


def test_service_and_endpoints_show_selector_and_not_ready():
    t, _ = tools()
    svc = json.loads(t.get_service("shop", "web"))
    assert svc["selector"] == {"app": "web"} and svc["ports"][0]["targetPort"] == 8080
    ep = json.loads(t.list_endpointslices("shop", "web"))
    assert ep["ready_endpoints"] == 1 and ep["slices"][0]["not_ready"] == 1
    assert ep["slices"][0]["pods"] == ["web-1", "web-2"]
    assert json.loads(t.list_networkpolicies("shop"))[0]["policyTypes"] == ["Ingress"]


def test_storage_tools_surface_provisioning_failure():
    t, _ = tools()
    pvc = json.loads(t.get_pvc("shop", "data"))
    assert pvc["phase"] == "Pending" and "ProvisioningFailed" in pvc["events"][0]
    assert json.loads(t.get_storageclass("gp3"))["isDefault"] is True


def test_replicasets_filtered_by_deployment_and_show_admission_failure():
    t, _ = tools()
    out = json.loads(t.list_replicasets("shop", "web"))
    assert [r["name"] for r in out] == ["web-aaa"]
    assert "admission webhook" in out[0]["conditions"][0]["message"]
    assert json.loads(t.get_node_conditions("node-1"))["conditions"]["Ready"] == "False"


def test_namespace_allowlist_blocks_before_kubectl():
    t, k = tools(allowed_namespaces={"boutique-lab"})
    t.get_service("boutique-lab", "web")
    n = len(k.calls)
    with pytest.raises(ValueError, match="not allowed"):
        t.get_service("kube-system", "web")
    assert len(k.calls) == n


def test_invalid_names_rejected_for_new_tools():
    t, k = tools()
    for fn, args in (
        (t.get_service, ("shop", "a b")),
        (t.get_pvc, ("Shop", "x")),
        (t.get_storageclass, ("x;y",)),
        (t.get_node_conditions, ("../n",)),
    ):
        with pytest.raises(ValueError):
            fn(*args)
    assert k.calls == []


def _call(server, name, args, identity="kubeops-agent"):
    async def go():
        tok = current_identity.set(identity)
        try:
            async with Client(server) as c:
                r = await c.call_tool(name, args)
                return "".join(x.text for x in r.content if hasattr(x, "text"))
        finally:
            current_identity.reset(tok)

    return asyncio.run(go())


def test_mcp_smoke_every_tool_callable_through_a_client():
    t, _ = tools()
    server = build_server(t)
    calls = {
        "get_pod": {"namespace": "shop", "pod": "p"},
        "describe_pod": {"namespace": "shop", "pod": "p"},
        "pod_events": {"namespace": "shop", "pod": "p"},
        "pod_logs": {"namespace": "shop", "pod": "p"},
        "top_pod": {"namespace": "shop", "pod": "p"},
        "owner_of": {"namespace": "shop", "name": "p"},
        "get_deployment": {"namespace": "shop", "name": "web"},
        "get_service": {"namespace": "shop", "name": "web"},
        "list_endpointslices": {"namespace": "shop", "service": "web"},
        "list_networkpolicies": {"namespace": "shop"},
        "get_pvc": {"namespace": "shop", "name": "data"},
        "get_storageclass": {"name": "gp3"},
        "list_replicasets": {"namespace": "shop", "deployment": "web"},
        "get_node_conditions": {"node": "n1"},
        "list_pods": {"namespace": "shop"},
        "namespace_events": {"namespace": "shop"},
        "get_hpa": {"namespace": "shop", "name": "web"},
        "get_job": {"namespace": "shop", "name": "batch"},
        "list_pdbs": {"namespace": "shop"},
        "get_resourcequota": {"namespace": "shop"},
        "get_ingress": {"namespace": "shop", "name": "web"},
        "list_webhook_configurations": {},
        "get_crd": {"name": "certificates.cert-manager.io"},
        "list_custom_resources": {"resource": "certificates.cert-manager.io", "namespace": "shop"},
        "describe_resource": {"kind": "deployment", "name": "web", "namespace": "shop"},
        "list_nodes": {},
        "get_pv": {"name": "pv-1"},
        "list_volumeattachments": {},
        "get_configmap": {"namespace": "shop", "name": "cfg"},
        "get_statefulset": {"namespace": "shop", "name": "db"},
        "get_daemonset": {"namespace": "shop", "name": "agent"},
        "get_cronjob": {"namespace": "shop", "name": "nightly"},
        "list_workloads": {"namespace": "shop"},
    }
    assert set(calls) == set(TOOL_NAMES)
    listed = asyncio.run(_list(server))
    assert listed == set(TOOL_NAMES)


async def _list(server):
    async with Client(server) as c:
        return {x.name for x in (await c.list_tools()).tools}


def test_missing_resource_returns_structured_error_not_a_crash():
    t, _ = tools()
    out = json.loads(
        _call(build_server(t), "get_service", {"namespace": "shop", "name": "notfound"})
    )
    assert out["error"] == "not_found"


def test_oversized_logs_and_bad_namespace_are_structured_errors():
    t, _ = tools(allowed_namespaces={"shop"})
    s = build_server(t)
    assert (
        json.loads(_call(s, "pod_logs", {"namespace": "shop", "pod": "p", "tail_lines": 9999}))[
            "error"
        ]
        == "invalid_argument"
    )
    assert (
        json.loads(_call(s, "get_service", {"namespace": "kube-system", "name": "x"}))["error"]
        == "forbidden"
    )


POLICY = Policy({"kubeops-agent": {"get_service"}, "kubeops-executor": set()}, {"get_secret"})


def test_gateway_allows_denies_and_audits():
    t, k = tools()
    sink = MemorySink()
    s = build_server(t, POLICY, sink)
    ok = _call(s, "get_service", {"namespace": "shop", "name": "web"})
    assert "selector" in ok
    denied = json.loads(_call(s, "get_pvc", {"namespace": "shop", "name": "data"}))
    assert denied["error"] == "denied"
    wrong = json.loads(
        _call(s, "get_service", {"namespace": "shop", "name": "web"}, "kubeops-executor")
    )
    assert wrong["error"] == "denied"
    nobody = json.loads(_call(s, "get_service", {"namespace": "shop", "name": "web"}, None))
    assert nobody["error"] == "denied"
    assert [r["decision"] for r in sink.records if r["event"] == "decision"] == [
        "allow",
        "deny",
        "deny",
        "deny",
    ]
    decisions = [r for r in sink.records if r["event"] == "decision"]
    assert all("args_hash" in r and "name" not in r for r in decisions)
    assert not any("pvc" in " ".join(c) for c in k.calls)  # denied calls never reached kubectl


def test_policy_file_loads_and_never_allow_wins(tmp_path):
    p = tmp_path / "p.yaml"
    p.write_text("identities:\n  a:\n    allow: [get_secret, get_pod]\nnever_allow: [get_secret]\n")
    pol = Policy.load(p)
    assert pol.decide("a", "get_pod").allowed
    assert not pol.decide("a", "get_secret").allowed
    assert not pol.decide("ghost", "get_pod").allowed


def test_repo_policy_has_no_write_or_secret_tools_for_agent():
    pol = Policy.load("src/gateway/policy.yaml")
    for tool in TOOL_NAMES:
        assert pol.decide("kubeops-agent", tool).allowed
    for bad in ("get_secret", "exec_in_pod", "delete_resource", "patch_service_selector"):
        assert not pol.decide("kubeops-agent", bad).allowed


def test_static_token_auth():
    a = StaticTokenAuth.from_env_string("t1=kubeops-agent, t2=kubeops-executor")
    assert a.authenticate("t1") == "kubeops-agent" and a.authenticate("t2") == "kubeops-executor"
    assert a.authenticate("nope") is None and a.authenticate(None) is None
    assert FakeAuth("x").authenticate(None) == "x"


def test_extension_tools_show_webhooks_crds_and_operator_conditions():
    t, _ = tools()
    hooks = json.loads(t.list_webhook_configurations())
    assert hooks[0]["failurePolicy"] == "Fail" and hooks[0]["service"] == "policy/hook"
    assert (
        json.loads(t.get_crd("certificates.cert-manager.io"))["conditions"][0]["type"]
        == "Established"
    )
    crs = json.loads(t.list_custom_resources("certificates.cert-manager.io", "shop"))
    assert crs["items"][0]["conditions"][0]["message"] == "issuer not found"


def test_custom_resource_tool_refuses_secrets_and_odd_names():
    t, _ = tools()
    for bad in ("secrets", "secrets.v1", "Secrets", "a b", "x;y", ""):
        with pytest.raises(ValueError):
            t.list_custom_resources(bad, "shop")
