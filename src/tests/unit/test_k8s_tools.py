import asyncio
import json

import pytest

from mcp_server.k8s.server import TOOL_NAMES, build_server
from mcp_server.k8s.tools import K8sTools, make_kubectl

POD = {
    "metadata": {"ownerReferences": [{"kind": "ReplicaSet", "name": "checkout-7d9f"}]},
    "spec": {
        "nodeName": "n1",
        "containers": [{"name": "server", "resources": {"limits": {"memory": "20Mi"}}}],
    },
    "status": {
        "phase": "Running",
        "conditions": [{"type": "Ready", "status": "False"}],
        "containerStatuses": [
            {
                "name": "server",
                "ready": False,
                "restartCount": 5,
                "lastState": {"terminated": {"reason": "OOMKilled", "exitCode": 137}},
            }
        ],
    },
}
RS = {"metadata": {"ownerReferences": [{"kind": "Deployment", "name": "checkout"}]}}
EVENTS = {
    "items": [
        {
            "lastTimestamp": "2026-01-01T00:02:00Z",
            "type": "Warning",
            "reason": "BackOff",
            "count": 4,
            "message": "back-off",
        },
        {
            "lastTimestamp": "2026-01-01T00:01:00Z",
            "type": "Warning",
            "reason": "OOMKilling",
            "message": "killed",
        },
    ]
}


class FakeKubectl:
    def __init__(self):
        self.calls: list[list[str]] = []

    def __call__(self, args):
        self.calls.append(args)
        if args[:3] == ["get", "pod", "checkout-abc"]:
            return json.dumps(POD)
        if args[:3] == ["get", "rs", "checkout-7d9f"]:
            return json.dumps(RS)
        if args[:2] == ["get", "events"]:
            return json.dumps(EVENTS)
        return "ok"


def tools():
    k = FakeKubectl()
    return K8sTools(k), k


def test_owner_resolves_pod_to_deployment():
    t, _ = tools()
    assert "Deployment checkout" in t.owner_of("shop", "checkout-abc")


def test_pod_summary_exposes_last_termination():
    t, _ = tools()
    out = json.loads(t.get_pod("shop", "checkout-abc"))
    assert out["containers"][0]["lastState"]["terminated"]["reason"] == "OOMKilled"
    assert out["containers"][0]["resources"]["limits"]["memory"] == "20Mi"


def test_events_are_sorted_oldest_first():
    t, _ = tools()
    lines = t.pod_events("shop", "checkout-abc").splitlines()
    assert "OOMKilling" in lines[0] and "BackOff x4" in lines[1]


@pytest.mark.parametrize("bad", ["", "Bad_Name", "a; rm -rf /", "../etc", "-x", "a b", "$(id)"])
def test_names_are_validated(bad):
    t, k = tools()
    with pytest.raises(ValueError):
        t.describe_pod("shop", bad)
    with pytest.raises(ValueError):
        t.describe_pod(bad, "pod")
    assert k.calls == []  # nothing reached kubectl


def test_logs_tail_over_limit_is_rejected_and_previous_flag_set():
    t, k = tools()
    t.pod_logs("shop", "checkout-abc", previous=True, tail_lines=500)
    assert "--previous" in k.calls[-1] and "500" in k.calls[-1]
    calls = len(k.calls)
    for bad in (0, 501, 99999):
        with pytest.raises(ValueError, match="tail_lines"):
            t.pod_logs("shop", "checkout-abc", tail_lines=bad)
    assert len(k.calls) == calls  # rejected before kubectl


@pytest.mark.parametrize(
    "verb", ["delete", "apply", "patch", "exec", "edit", "scale", "rollout", ""]
)
def test_kubectl_wrapper_refuses_write_verbs(verb):
    run = make_kubectl()
    with pytest.raises(ValueError, match="read-only"):
        run([verb, "pod", "x"])


def test_no_write_tools_exist_on_the_tool_class():
    public = {n for n in dir(K8sTools) if not n.startswith("_")}
    assert not any(
        w in n for n in public for w in ("delete", "apply", "patch", "scale", "restart", "exec")
    )


def test_mcp_server_lists_only_read_tools_and_serves_calls():
    t, _ = tools()
    server = build_server(t)
    names = {x.name for x in asyncio.run(server.list_tools())}
    assert names == set(TOOL_NAMES)
    result = asyncio.run(
        server.call_tool("owner_of", {"namespace": "shop", "name": "checkout-abc"})
    )
    assert "Deployment checkout" in str(result)


def test_get_deployment_validates_and_summarises():
    dep = {
        "spec": {"replicas": 2, "template": {"spec": {"containers": [{"image": "shop:1"}]}}},
        "status": {"availableReplicas": 1, "readyReplicas": 1, "updatedReplicas": 2},
    }
    seen: list[list[str]] = []

    def fake(args: list[str]) -> str:
        seen.append(args)
        return json.dumps(dep)

    out = json.loads(K8sTools(fake).get_deployment("shop", "checkout"))
    assert out["desired"] == 2 and out["ready"] == 1 and out["images"] == ["shop:1"]
    assert seen[0][:3] == ["get", "deployment", "checkout"]
    with pytest.raises(ValueError):
        K8sTools(fake).get_deployment("shop", "bad name;rm")
