"""The same tool list must hold everywhere: server, client allowlist, gateway policy, reader protocol."""

import inspect

from adapters.k8s import K8sReader
from adapters.mcp_k8s import ALLOWED_TOOLS, McpK8sReader
from core.collector import COLLECTORS, REQUIRES
from core.triage import MAX_COLLECTORS, load_playbooks
from gateway.policy import Policy
from mcp_server.k8s.server import TOOL_NAMES
from mcp_server.k8s.tools import K8sTools


def protocol_methods() -> set[str]:
    return {
        n for n, _ in inspect.getmembers(K8sReader, inspect.isfunction) if not n.startswith("_")
    }


def test_tool_lists_agree_across_server_client_and_policy():
    pol = Policy.load("src/gateway/policy.yaml")
    in_policy = {t for t in TOOL_NAMES if pol.decide("kubeops-agent", t).allowed}
    assert set(TOOL_NAMES) == set(ALLOWED_TOOLS) == in_policy


def test_both_readers_implement_the_whole_protocol_with_the_same_signatures():
    for impl in (K8sTools, McpK8sReader):
        for name in protocol_methods():
            assert hasattr(impl, name), f"{impl.__name__} lacks {name}"
            want = inspect.signature(getattr(K8sReader, name)).parameters
            got = inspect.signature(getattr(impl, name)).parameters
            assert list(got) == list(want), f"{impl.__name__}.{name} signature differs"


def test_every_protocol_method_is_a_server_tool_and_nothing_else():
    assert protocol_methods() == set(TOOL_NAMES)


def test_playbooks_only_use_known_collectors_and_stay_bounded():
    assert set(COLLECTORS) == set(REQUIRES)
    for pb in load_playbooks().values():
        assert set(pb.collect) <= set(COLLECTORS), pb.name
        assert 0 < len(pb.collect) <= MAX_COLLECTORS, pb.name


def test_oversized_playbook_is_rejected(tmp_path):
    import pytest

    (tmp_path / "generic.yaml").write_text("name: generic\ncollect: [owner]\n")
    (tmp_path / "big.yaml").write_text(
        "name: big\nmatch: {alertnames: [X]}\ncollect: [" + ",".join(["owner"] * 13) + "]\n"
    )
    with pytest.raises(ValueError, match="max"):
        load_playbooks(tmp_path)
