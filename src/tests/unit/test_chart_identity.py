"""Rendered chart: SPIFFE identity mode and MCP impersonation have the permission shape we claim."""

import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

CHART = Path(__file__).parents[3] / "deploy" / "helm" / "kubeops"
AGENT_ID = "spiffe://kubeops.local/ns/kubeops/sa/kubeops-agent"
pytestmark = pytest.mark.skipif(shutil.which("helm") is None, reason="helm not installed")


def render(*sets):
    args = ["helm", "template", "k", str(CHART), "-n", "kubeops", "--set", "executor.enabled=true"]
    for s in sets:
        args += ["--set", s]
    out = subprocess.run(args, check=True, capture_output=True, text=True).stdout
    return [d for d in yaml.safe_load_all(out) if d]


def find(docs, kind, name):
    return [d for d in docs if d["kind"] == kind and d["metadata"]["name"] == name]


def mcp_env(docs):
    dep = find(docs, "Deployment", "kubeops-mcp")[0]
    return {
        e["name"]: e.get("value") for e in dep["spec"]["template"]["spec"]["containers"][0]["env"]
    }


def test_default_mode_is_unchanged_serviceaccount_and_no_impersonation():
    docs = render()
    assert mcp_env(docs)["MCP_AUTH"] == "tokenreview" and "MCP_IMPERSONATE" not in mcp_env(docs)
    assert not find(docs, "ClusterRole", "kubeops-kubeops-impersonate")
    cr = find(docs, "ClusterRoleBinding", "kubeops-kubeops-cluster-reader")[0]
    assert cr["subjects"][0]["kind"] == "ServiceAccount"


def test_spiffe_mode_impersonation_grants_reads_to_the_id_and_none_to_the_server():
    docs = render("identity.mode=spiffe")
    env = mcp_env(docs)
    assert env["MCP_AUTH"] == "spiffe" and env["MCP_IMPERSONATE"] == "1"
    # the server may impersonate ONLY the agent's ID, plus the authenticated group
    rules = find(docs, "ClusterRole", "kubeops-kubeops-impersonate")[0]["rules"]
    users = next(r for r in rules if r["resources"] == ["users"])
    assert users["resourceNames"] == [AGENT_ID] and users["verbs"] == ["impersonate"]
    groups = next(r for r in rules if r["resources"] == ["groups"])
    assert groups["resourceNames"] == ["system:authenticated"]
    assert not any("serviceaccounts" in r["resources"] for r in rules)
    # every read binding names the SPIFFE ID; none gives the MCP ServiceAccount read access
    readers = [
        d
        for d in docs
        if d["kind"] in ("RoleBinding", "ClusterRoleBinding") and "reader" in d["metadata"]["name"]
    ]
    assert readers
    for b in readers:
        assert [(s["kind"], s["name"]) for s in b["subjects"]] == [("User", AGENT_ID)]


def test_spiffe_mode_keys_both_policies_by_spiffe_id_and_mounts_the_socket():
    docs = render("identity.mode=spiffe")
    mcp_policy = yaml.safe_load(
        find(docs, "ConfigMap", "kubeops-mcp-policy")[0]["data"]["policy.yaml"]
    )
    assert AGENT_ID in mcp_policy["identities"] and "kubeops-agent" not in mcp_policy["identities"]
    ex = yaml.safe_load(
        find(docs, "ConfigMap", "kubeops-executor-policy")[0]["data"]["policy.yaml"]
    )
    assert list(ex["identities"]) == [AGENT_ID]
    for name in ("kubeops-agent", "kubeops-mcp", "kubeops-executor"):
        spec = find(docs, "Deployment", name)[0]["spec"]["template"]["spec"]
        assert any(v.get("csi", {}).get("driver") == "csi.spiffe.io" for v in spec["volumes"])


def test_extra_impersonated_users_are_explicit():
    docs = render(
        "identity.mode=spiffe", "identity.impersonate.users={spiffe://kubeops.local/ns/dev/sa/a}"
    )
    rules = find(docs, "ClusterRole", "kubeops-kubeops-impersonate")[0]["rules"]
    users = next(r for r in rules if r["resources"] == ["users"])
    assert users["resourceNames"] == ["spiffe://kubeops.local/ns/dev/sa/a"]


def test_impersonation_can_be_switched_off_in_spiffe_mode():
    docs = render("identity.mode=spiffe", "identity.impersonate.enabled=false")
    assert "MCP_IMPERSONATE" not in mcp_env(docs) and mcp_env(docs)["MCP_AUTH"] == "spiffe"
    assert not find(docs, "ClusterRole", "kubeops-kubeops-impersonate")


# ---- pod hardening and network isolation, in both identity modes -----------------------------------
MODES = ["serviceaccount", "spiffe"]


def deployments(docs):
    return [d for d in docs if d["kind"] == "Deployment"]


@pytest.mark.parametrize("mode", MODES)
def test_every_pod_is_non_root_with_a_seccomp_profile_and_no_host_access(mode):
    deps = deployments(render(f"identity.mode={mode}"))
    assert {d["metadata"]["name"] for d in deps} == {
        "kubeops-agent",
        "kubeops-mcp",
        "kubeops-executor",
    }
    for d in deps:
        spec = d["spec"]["template"]["spec"]
        psc = spec["securityContext"]
        assert psc["runAsNonRoot"] is True and psc["runAsUser"] > 0, d["metadata"]["name"]
        assert psc["seccompProfile"]["type"] == "RuntimeDefault"
        assert not any(spec.get(k) for k in ("hostNetwork", "hostPID", "hostIPC")), d["metadata"][
            "name"
        ]
        assert not any(v.get("hostPath") for v in spec.get("volumes", [])), "no hostPath volumes"


@pytest.mark.parametrize("mode", MODES)
def test_every_container_drops_capabilities_and_has_a_read_only_root(mode):
    for d in deployments(render(f"identity.mode={mode}")):
        for c in d["spec"]["template"]["spec"]["containers"]:
            sc = c["securityContext"]
            name = f"{d['metadata']['name']}/{c['name']}"
            assert sc["allowPrivilegeEscalation"] is False, name
            assert sc["readOnlyRootFilesystem"] is True, name
            assert sc["capabilities"]["drop"] == ["ALL"], name
            assert not sc.get("privileged"), name
            assert c["resources"].get("limits"), f"{name} has no resource limits"


@pytest.mark.parametrize("mode", MODES)
def test_the_agent_pod_mounts_no_kubernetes_api_token(mode):
    # The agent holds the LLM key and talks to the internet: it must have no API access of its own.
    agent = find(render(f"identity.mode={mode}"), "Deployment", "kubeops-agent")[0]
    assert agent["spec"]["template"]["spec"]["automountServiceAccountToken"] is False


@pytest.mark.parametrize("mode", MODES)
def test_network_policies_isolate_the_services(mode):
    docs = render(f"identity.mode={mode}")
    pols = {d["metadata"]["name"]: d["spec"] for d in docs if d["kind"] == "NetworkPolicy"}
    assert {
        "default-deny-ingress",
        "allow-agent-to-mcp",
        "allow-agent-to-executor",
        "allow-ingress-to-agent",
        "agent-egress",
    } <= set(pols)
    deny = pols["default-deny-ingress"]
    assert (
        deny["podSelector"] == {} and "Ingress" in deny["policyTypes"] and not deny.get("ingress")
    )
    for name in ("allow-agent-to-mcp", "allow-agent-to-executor"):
        sources = [f for rule in pols[name]["ingress"] for f in rule["from"]]
        assert len(sources) == 1, f"{name}: ingress must come from exactly one source"
        assert sources[0]["podSelector"]["matchLabels"]["app.kubernetes.io/name"] == "kubeops-agent"
        assert "namespaceSelector" not in sources[0]  # same namespace only


def test_network_policies_can_be_turned_off_only_explicitly():
    docs = render("networkPolicy.enabled=false")
    assert not [d for d in docs if d["kind"] == "NetworkPolicy"]
    assert [d for d in docs if d["kind"] == "NetworkPolicy"] == []
    assert [d for d in render() if d["kind"] == "NetworkPolicy"]  # on by default
