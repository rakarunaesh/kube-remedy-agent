"""list_pods, namespace_events, get_hpa, get_job, list_pdbs, get_resourcequota, get_ingress."""

import json

import pytest

from mcp_server.k8s.tools import K8sTools


def kubectl(data):
    calls = []

    def run(args):
        calls.append(args)
        return json.dumps(data)

    run.calls = calls
    return run


def pod(name, ready, restarts, labels):
    return {
        "metadata": {"name": name, "labels": labels},
        "status": {
            "phase": "Running",
            "containerStatuses": [{"ready": ready, "restartCount": restarts}],
        },
    }


def test_list_pods_shows_labels_for_selector_comparison_and_truncates():
    k = kubectl({"items": [pod("web-1", True, 0, {"app": "web-v2"}), pod("web-2", False, 3, {})]})
    out = json.loads(K8sTools(k).list_pods("shop", "app=web"))
    assert out["count"] == 2 and out["pods"][0]["labels"] == {"app": "web-v2"}
    assert out["pods"][1]["ready"] == "0/1" and out["pods"][1]["restarts"] == 3
    assert ["-l", "app=web"] == k.calls[0][4:6]
    big = kubectl({"items": [pod(f"p{i}", True, 0, {}) for i in range(80)]})
    o = json.loads(K8sTools(big).list_pods("shop"))
    assert len(o["pods"]) == 50 and o["truncated"] == 30


@pytest.mark.parametrize("bad", ["app=web;rm", "app", "a=b c", "$(x)=y", "app=web,"])
def test_list_pods_rejects_unsafe_selectors_before_kubectl(bad):
    k = kubectl({})
    with pytest.raises(ValueError):
        K8sTools(k).list_pods("shop", bad)
    assert k.calls == []


def test_namespace_events_sorted_limited_and_bounded():
    items = [
        {
            "lastTimestamp": f"2025-01-01T00:00:0{i}Z",
            "type": "Warning",
            "reason": f"R{i}",
            "involvedObject": {"kind": "ReplicaSet", "name": "web"},
            "message": f"m{i}",
        }
        for i in (3, 1, 2)
    ]
    out = K8sTools(kubectl({"items": items})).namespace_events("shop", limit=2).splitlines()
    assert len(out) == 2 and "R2" in out[0] and "R3" in out[1] and "ReplicaSet/web" in out[0]
    for bad in (0, 201):
        with pytest.raises(ValueError):
            K8sTools(kubectl({})).namespace_events("shop", limit=bad)
    assert K8sTools(kubectl({"items": []})).namespace_events("shop") == "no events"


def test_hpa_job_and_pdb_summaries():
    hpa = {
        "spec": {"minReplicas": 2, "maxReplicas": 5, "metrics": [{"type": "Resource"}]},
        "status": {
            "currentReplicas": 5,
            "desiredReplicas": 5,
            "conditions": [
                {
                    "type": "ScalingActive",
                    "status": "False",
                    "reason": "FailedGetResourceMetric",
                    "message": "missing request for cpu",
                }
            ],
        },
    }
    o = json.loads(K8sTools(kubectl(hpa)).get_hpa("shop", "web"))
    assert o["max"] == 5 and o["conditions"][0]["reason"] == "FailedGetResourceMetric"
    job = {
        "spec": {"backoffLimit": 3},
        "status": {
            "failed": 4,
            "conditions": [{"type": "Failed", "status": "True", "reason": "BackoffLimitExceeded"}],
        },
    }
    j = json.loads(K8sTools(kubectl(job)).get_job("shop", "batch"))
    assert j["failed"] == 4 and j["conditions"][0]["reason"] == "BackoffLimitExceeded"
    pdb = {
        "items": [
            {
                "metadata": {"name": "web"},
                "spec": {"minAvailable": 2, "selector": {"matchLabels": {"app": "web"}}},
                "status": {"disruptionsAllowed": 0, "currentHealthy": 2, "desiredHealthy": 2},
            }
        ]
    }
    assert json.loads(K8sTools(kubectl(pdb)).list_pdbs("shop"))[0]["disruptionsAllowed"] == 0
    assert K8sTools(kubectl({"items": []})).list_pdbs("shop") == '"no pod disruption budgets"'


def test_resourcequota_reports_resources_at_limit_with_unit_aware_comparison():
    q = {
        "items": [
            {
                "metadata": {"name": "compute"},
                "status": {
                    "hard": {"requests.cpu": "2", "requests.memory": "4Gi", "pods": "10"},
                    "used": {"requests.cpu": "2000m", "requests.memory": "1Gi", "pods": "10"},
                },
            }
        ]
    }
    o = json.loads(K8sTools(kubectl(q)).get_resourcequota("shop"))[0]
    assert sorted(o["at_limit"]) == ["pods", "requests.cpu"]  # 2000m == 2, 1Gi < 4Gi


def test_ingress_maps_hosts_to_backends_and_address():
    ing = {
        "spec": {
            "ingressClassName": "nginx",
            "rules": [
                {
                    "host": "shop.example.test",
                    "http": {
                        "paths": [
                            {
                                "path": "/",
                                "backend": {"service": {"name": "web", "port": {"number": 80}}},
                            }
                        ]
                    },
                }
            ],
        },
        "status": {"loadBalancer": {}},
    }
    o = json.loads(K8sTools(kubectl(ing)).get_ingress("shop", "web"))
    assert o["rules"] == [{"host": "shop.example.test", "path": "/", "service": "web", "port": 80}]
    assert o["address"] == []  # empty address is itself a finding


def test_new_tools_respect_the_namespace_allowlist():
    k = kubectl({"items": []})
    t = K8sTools(k, allowed_namespaces={"lab"})
    for call in (t.list_pods, t.namespace_events, t.list_pdbs, t.get_resourcequota):
        with pytest.raises(ValueError, match="not allowed"):
            call("kube-system")
    assert k.calls == []
