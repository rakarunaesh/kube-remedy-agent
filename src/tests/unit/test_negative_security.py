"""Things that must never be possible, checked against the policy files we ship.

A failing test here means a change widened access. Do not "fix" it by editing the test; the change needs the
security review described in docs/GOVERNANCE.md.
"""

import re
from pathlib import Path

import pytest
import yaml

from gateway.policy import Policy
from mcp_server.k8s.server import TOOL_NAMES

GATEWAY = Path(__file__).parents[2] / "gateway"
READ_POLICY = GATEWAY / "policy.yaml"
HELM = Path(__file__).parents[3] / "deploy" / "helm" / "kubeops"
SRC = Path(__file__).parents[2]

DANGEROUS = ["get_secret", "list_secrets", "exec_in_pod", "delete_resource"]
WRITE_WORDS = re.compile(
    r"(delete|exec|create|apply|patch|scale|restart|rollout|edit|update|drain|cordon)"
)
SPIFFE_DEV = "spiffe://example.org/ns/dev/sa/alice"


def identities(path):
    cfg = yaml.safe_load(path.read_text())
    return [*cfg["identities"], "somebody-unlisted", SPIFFE_DEV, None]


@pytest.mark.parametrize("path", [READ_POLICY], ids=["read"])
@pytest.mark.parametrize("tool", DANGEROUS)
def test_secret_exec_and_delete_are_denied_to_every_identity(path, tool):
    p = Policy.load(path)
    for who in identities(path):
        assert not p.decide(who, tool).allowed, f"{tool} allowed for {who}"


@pytest.mark.parametrize("tool", DANGEROUS)
def test_no_such_tool_is_even_registered_on_the_read_server(tool):
    assert tool not in TOOL_NAMES


def test_the_read_server_exposes_only_read_shaped_tools():
    bad = [t for t in TOOL_NAMES if WRITE_WORDS.search(t)]
    assert bad == [], f"tool names that sound like writes: {bad}"


def test_the_read_policy_grants_no_write_shaped_tool_and_no_critical_grant():
    cfg = yaml.safe_load(READ_POLICY.read_text())
    for who, grants in cfg["identities"].items():
        allow = (grants or {}).get("allow") or []
        assert not [t for t in allow if WRITE_WORDS.search(t)], f"{who} can call a write tool"
        assert not (grants or {}).get("allow_critical"), (
            f"{who} has a critical grant on the read server"
        )


def test_every_allowed_read_tool_actually_exists():
    cfg = yaml.safe_load(READ_POLICY.read_text())
    for who, grants in cfg["identities"].items():
        unknown = set((grants or {}).get("allow") or []) - set(TOOL_NAMES)
        assert not unknown, f"{who} is allowed tools that do not exist: {unknown}"


def test_no_identity_can_reach_a_write_because_there_is_no_write_tool():
    p = Policy.load(READ_POLICY)
    for who in (
        "kubeops-agent",
        "kubeops-mcp",
        "kubeops-executor",
        "somebody-unlisted",
        SPIFFE_DEV,
        None,
    ):
        for tool in ("patch_service_selector", "rollout_restart", "scale", "apply"):
            assert not p.decide(who, tool).allowed, (who, tool)


def test_no_rbac_rule_in_the_chart_or_manifests_grants_a_write_verb():
    """The agent only recommends; a human runs every command. Nothing we deploy may write to the cluster.

    The one allowed `create` is TokenReview (checking who is calling) and `impersonate` is only on the
    listed identities; neither changes a workload.
    """
    allowed = {"get", "list", "watch", "create", "impersonate"}
    files = [*HELM.glob("templates/rbac*.yaml"), *(HELM.parents[1] / "k8s").glob("*rbac*.yaml")]
    assert files
    for f in files:
        text = f.read_text()
        for verbs in re.findall(r"verbs:\s*\[([^\]]*)\]", text):
            got = {v.strip().strip("\"'") for v in verbs.split(",") if v.strip()}
            assert got <= allowed, f"{f.name}: write verbs {got - allowed}"
        for m in re.finditer(r"verbs: \[\"create\"\]", text):
            ctx = text[max(0, m.start() - 160) : m.start()]
            assert "tokenreviews" in ctx, f"{f.name}: `create` on something other than tokenreviews"


def test_no_source_file_runs_a_kubectl_write_verb():
    """Code may only spell kubectl read verbs; `core/commands.py` renders TEXT for a human, never runs it."""
    write = re.compile(
        r"""["'](apply|patch|delete|replace|scale|rollout|set|edit|create|drain|cordon|exec)["']"""
    )
    for f in (SRC / "adapters").rglob("*.py"):
        assert not write.search(f.read_text()), f"{f} spells a kubectl write verb"
    text = (SRC / "mcp_server" / "k8s" / "tools.py").read_text()
    assert not write.search(text)
