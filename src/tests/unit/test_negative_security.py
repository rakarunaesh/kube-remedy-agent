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
EXEC_POLICY = GATEWAY / "executor_policy.yaml"

DANGEROUS = ["get_secret", "list_secrets", "exec_in_pod", "delete_resource"]
WRITE_WORDS = re.compile(
    r"(delete|exec|create|apply|patch|scale|restart|rollout|edit|update|drain|cordon)"
)
SPIFFE_DEV = "spiffe://example.org/ns/dev/sa/alice"


def identities(path):
    cfg = yaml.safe_load(path.read_text())
    return [*cfg["identities"], "somebody-unlisted", SPIFFE_DEV, None]


@pytest.mark.parametrize("path", [READ_POLICY, EXEC_POLICY], ids=["read", "executor"])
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


def test_only_the_agent_may_call_the_one_write_tool():
    p = Policy.load(EXEC_POLICY)
    assert p.is_critical("patch_service_selector")
    assert p.decide("kubeops-agent", "patch_service_selector").allowed
    for who in ("kubeops-mcp", "kubeops-executor", "somebody-unlisted", SPIFFE_DEV, None):
        assert not p.decide(who, "patch_service_selector").allowed, who


def test_the_executor_policy_lists_no_other_tool():
    cfg = yaml.safe_load(EXEC_POLICY.read_text())
    granted = {
        t
        for g in cfg["identities"].values()
        for key in ("allow", "allow_critical")
        for t in (g or {}).get(key) or []
    }
    assert granted == {"patch_service_selector"}


def test_the_agent_can_use_no_tool_the_executor_does_not_offer_for_writes():
    # the only action ids the planner may propose and policy may allow is the selector patch
    from core.policy import FIX_POLICY

    allowed = {a for env in FIX_POLICY.values() for a in env.get("allowed_actions", [])}
    assert allowed == {"patch_service_selector"}
