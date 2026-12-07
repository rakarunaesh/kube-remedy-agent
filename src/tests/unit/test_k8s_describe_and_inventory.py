"""describe_resource, the inventory reads, owner chains, Gateway API tracing, and the upgraded tools."""

import json

import pytest

from mcp_server.k8s.common import KubectlError
from mcp_server.k8s.tools import K8sTools


class Router:
    """Fake kubectl: first rule whose words all appear in the command wins."""

    def __init__(self, rules):
        self.rules, self.calls = rules, []

    def __call__(self, args):
        self.calls.append(args)
        text = " ".join(args) + " "
        for words, data in self.rules:
            if all(w in text for w in words.split("|")):
                if isinstance(data, Exception):
                    raise data
                return json.dumps(data)
        raise KubectlError(f"Error from server (NotFound): not found: {text}")


def tools(rules, **kw):
    r = Router(rules)
    return K8sTools(r, **kw), r


EVENTS = {
    "items": [
        {
            "type": "Warning",
            "reason": "BackOff",
            "message": "Back-off restarting failed container",
            "lastTimestamp": "2026-01-01T00:00:02Z",
            "involvedObject": {"kind": "Pod", "name": "web-1"},
        },
        {
            "type": "Normal",
            "reason": "Pulled",
            "message": "image present",
            "lastTimestamp": "2026-01-01T00:00:01Z",
            "involvedObject": {"kind": "Pod", "name": "web-1"},
        },
    ]
}
POD = {
    "metadata": {
        "uid": "u-123",
        "ownerReferences": [{"kind": "ReplicaSet", "name": "web-abc", "controller": True}],
    },
    "spec": {"nodeName": "n1"},
    "status": {
        "phase": "Running",
        "conditions": [
            {"type": "Ready", "status": "False", "reason": "ContainersNotReady", "message": "x"}
        ],
        "containerStatuses": [
            {
                "name": "app",
                "ready": False,
                "restartCount": 7,
                "state": {"waiting": {"reason": "CrashLoopBackOff", "message": "back-off 5m"}},
                "lastState": {"terminated": {"reason": "OOMKilled", "exitCode": 137}},
            }
        ],
    },
}


# ---- describe_resource ---------------------------------------------------------------------------
def test_describe_pod_gives_reasons_owner_conditions_and_events_for_that_uid():
    t, r = tools([("get|events", EVENTS), ("get|pods|web-1", POD)])
    out = json.loads(t.describe_resource("pod", "web-1", "shop"))
    assert out["uid"] == "u-123" and out["ownerReferences"][0]["kind"] == "ReplicaSet"
    assert out["conditions"][0]["reason"] == "ContainersNotReady"
    c = out["containers"][0]
    assert c["reason"] == "CrashLoopBackOff" and c["lastTerminated"]["reason"] == "OOMKilled"
    assert out["events"][-1].split(" ", 2)[1] == "Warning" and "BackOff" in out["events"][-1]
    ev_call = next(c for c in r.calls if "events" in c)
    assert "involvedObject.uid=u-123" in ev_call  # events are filtered to this object


def test_namespace_events_accepts_a_uid_filter_and_validates_it():
    t, r = tools([("events", EVENTS)])
    t.namespace_events("shop", uid="abc-1")
    assert "involvedObject.uid=abc-1" in r.calls[-1]
    t.namespace_events("shop")
    assert "--field-selector" not in r.calls[-1]
    for bad in ("a b", "x;y", "../u", ""[:0] + "!"):
        if bad:
            with pytest.raises(ValueError, match="uid"):
                t.namespace_events("shop", uid=bad)


def test_describe_deployment_reports_generation_and_replicas():
    dep = {
        "metadata": {"uid": "d1", "generation": 4},
        "spec": {"replicas": 3},
        "status": {
            "observedGeneration": 3,
            "readyReplicas": 1,
            "availableReplicas": 1,
            "updatedReplicas": 2,
            "conditions": [
                {"type": "Progressing", "status": "False", "reason": "ProgressDeadlineExceeded"}
            ],
        },
    }
    t, _ = tools([("events", {"items": []}), ("deployments", dep)])
    out = json.loads(t.describe_resource("Deployment", "web", "shop"))
    assert (out["generation"], out["observedGeneration"]) == (4, 3)
    assert out["desired"] == 3 and out["available"] == 1
    assert out["conditions"][0]["reason"] == "ProgressDeadlineExceeded"


def test_describe_pvc_and_node():
    pvc = {
        "metadata": {"uid": "p1"},
        "spec": {"storageClassName": "gp3", "resources": {"requests": {"storage": "1Gi"}}},
        "status": {"phase": "Pending"},
    }
    node = {
        "metadata": {"uid": "n1"},
        "spec": {"taints": [{"key": "k", "effect": "NoSchedule"}]},
        "status": {"conditions": [{"type": "Ready", "status": "False", "reason": "KubeletDown"}]},
    }
    t, r = tools([("events", {"items": []}), ("persistentvolumeclaims", pvc), ("nodes", node)])
    assert json.loads(t.describe_resource("pvc", "data", "shop"))["phase"] == "Pending"
    n = json.loads(t.describe_resource("node", "n1"))
    assert n["conditions"][0]["reason"] == "KubeletDown" and n["taints"]
    node_events = [c for c in r.calls if "events" in c][-1]
    assert "default" in node_events and "involvedObject.kind=Node" in " ".join(node_events)


def test_node_events_are_skipped_when_default_is_not_an_allowed_namespace():
    node = {"metadata": {}, "status": {}}
    t, r = tools([("nodes", node)], allowed_namespaces={"shop"})
    out = json.loads(t.describe_resource("node", "n1"))
    assert "default namespace" in out["events"] and not any("events" in c for c in r.calls)


def test_describe_argument_rules():
    t, r = tools([])
    with pytest.raises(ValueError, match="kind must be"):
        t.describe_resource("secret", "x", "shop")
    with pytest.raises(ValueError, match="namespace is required"):
        t.describe_resource("pod", "x")
    with pytest.raises(ValueError, match="invalid name"):
        t.describe_resource("pod", "a b", "shop")
    assert r.calls == []  # nothing reached kubectl


def test_describe_respects_the_namespace_allowlist():
    t, r = tools([], allowed_namespaces={"shop"})
    with pytest.raises(ValueError, match="not allowed"):
        t.describe_resource("pod", "x", "kube-system")
    assert r.calls == []


# ---- Gateway API: HTTPRoute -> Gateway -> backend Service -> EndpointSlices ------------------------
GW = "gateway.networking.k8s.io"
ROUTE = {
    "metadata": {"uid": "r1"},
    "spec": {
        "hostnames": ["shop.example.com"],
        "parentRefs": [{"name": "gw", "namespace": "infra", "sectionName": "https"}],
        "rules": [{"backendRefs": [{"name": "web", "port": 80, "weight": 1}]}],
    },
    "status": {
        "parents": [
            {
                "parentRef": {"name": "gw", "namespace": "infra"},
                "controllerName": "example.com/gateway-controller",
                "conditions": [
                    {"type": "Accepted", "status": "True", "reason": "Accepted"},
                    {
                        "type": "ResolvedRefs",
                        "status": "False",
                        "reason": "RefNotPermitted",
                        "message": "backend ref to infra/web not permitted by any ReferenceGrant",
                    },
                ],
            }
        ]
    },
}
GATEWAY = {
    "metadata": {"uid": "g1"},
    "spec": {
        "gatewayClassName": "envoy",
        "listeners": [
            {"name": "https", "port": 443, "protocol": "HTTPS", "hostname": "*.example.com"}
        ],
    },
    "status": {
        "addresses": [{"value": "10.0.0.9"}],
        "listeners": [
            {
                "name": "https",
                "attachedRoutes": 0,
                "conditions": [
                    {
                        "type": "Programmed",
                        "status": "False",
                        "reason": "Invalid",
                        "message": "no cert",
                    }
                ],
            }
        ],
    },
}


def test_failing_route_shows_accepted_and_resolvedrefs_with_the_reason():
    t, _ = tools([("events", {"items": []}), (f"httproutes.{GW}", ROUTE)])
    out = json.loads(t.describe_resource("httproute", "shop", "shop"))
    conds = {c["type"]: c for c in out["parents"][0]["conditions"]}
    assert conds["Accepted"]["status"] == "True"
    assert conds["ResolvedRefs"]["reason"] == "RefNotPermitted"
    assert out["backendRefs"][0]["name"] == "web" and out["parentRefs"][0]["name"] == "gw"
    assert out["hostnames"] == ["shop.example.com"]


def test_gateway_listener_status_is_merged_with_its_spec():
    t, _ = tools([("events", {"items": []}), (f"gateways.{GW}", GATEWAY)])
    out = json.loads(t.describe_resource("gateway", "gw", "infra"))
    ls = out["listeners"][0]
    assert ls["port"] == 443 and ls["attachedRoutes"] == 0
    assert ls["conditions"][0]["reason"] == "Invalid" and out["gatewayClassName"] == "envoy"


def test_gateway_api_discovery_through_list_custom_resources():
    grants = {
        "items": [
            {
                "metadata": {"name": "allow-web"},
                "spec": {
                    "from": [{"kind": "HTTPRoute", "namespace": "shop"}],
                    "to": [{"kind": "Service"}],
                },
            }
        ]
    }
    t, r = tools(
        [
            (f"referencegrants.{GW}", grants),
            (f"gatewayclasses.{GW}", {"items": [{"metadata": {"name": "envoy"}, "status": {}}]}),
            (f"httproutes.{GW}", {"items": [{"metadata": {"name": "shop"}, "status": {}}]}),
        ],
        allowed_namespaces={"shop"},
    )
    g = json.loads(t.list_custom_resources(f"referencegrants.{GW}", "shop"))
    assert g["items"][0]["from"][0]["kind"] == "HTTPRoute"
    assert json.loads(t.list_custom_resources(f"httproutes.{GW}", "shop"))["count"] == 1
    # GatewayClass is cluster-scoped: no namespace, no -n flag
    assert (
        json.loads(t.list_custom_resources(f"gatewayclasses.{GW}"))["items"][0]["name"] == "envoy"
    )
    assert "-n" not in next(c for c in r.calls if f"gatewayclasses.{GW}" in c)


def test_only_gatewayclasses_may_be_listed_without_a_namespace():
    t, r = tools([])
    with pytest.raises(ValueError, match="namespace is required"):
        t.list_custom_resources("certificates.cert-manager.io")
    with pytest.raises(ValueError, match="not allowed"):
        t.list_custom_resources("secrets", "shop")
    assert r.calls == []


def test_the_namespace_allowlist_applies_to_gateway_objects():
    t, r = tools([], allowed_namespaces={"shop"})
    with pytest.raises(ValueError, match="not allowed"):
        t.describe_resource("httproute", "x", "kube-system")
    with pytest.raises(ValueError, match="not allowed"):
        t.list_custom_resources(f"httproutes.{GW}", "kube-system")
    assert r.calls == []


# ---- the gateway (policy) covers storage class and Gateway API tools -------------------------------
def test_the_agent_gateway_allows_storageclass_and_gateway_reads_and_refuses_strangers():
    from pathlib import Path

    from gateway.policy import Policy

    pol = Policy.load(Path(__file__).parents[2] / "gateway" / "policy.yaml")
    for tool in (
        "get_storageclass",
        "get_pvc",
        "get_pv",
        "describe_resource",
        "list_custom_resources",
    ):
        assert pol.decide("kubeops-agent", tool).allowed, tool
        assert not pol.decide("someone-else", tool).allowed, tool
    assert not pol.decide("kubeops-executor", "describe_resource").allowed


# ---- inventory reads -----------------------------------------------------------------------------
def test_list_nodes_shows_ready_pressure_taints_and_zone():
    nodes = {
        "items": [
            {
                "metadata": {
                    "name": "n1",
                    "labels": {
                        "topology.kubernetes.io/zone": "eu-west-1a",
                        "node-role.kubernetes.io/control-plane": "",
                    },
                },
                "spec": {"taints": [{"key": "dedicated", "value": "gpu", "effect": "NoSchedule"}]},
                "status": {
                    "conditions": [
                        {"type": "Ready", "status": "True"},
                        {"type": "DiskPressure", "status": "True"},
                        {"type": "MemoryPressure", "status": "False"},
                    ],
                    "allocatable": {"cpu": "2", "memory": "4Gi", "ephemeral-storage": "9"},
                },
            }
        ]
    }
    t, _ = tools([("get|nodes", nodes)])
    n = json.loads(t.list_nodes())["nodes"][0]
    assert n["ready"] == "True" and n["pressure"] == ["DiskPressure"]
    assert n["taints"] == ["dedicated=gpu:NoSchedule"] and n["zone"] == "eu-west-1a"
    assert n["roles"] == ["control-plane"] and "ephemeral-storage" not in n["allocatable"]


def test_get_pv_shows_node_affinity_and_claim():
    pv = {
        "spec": {
            "capacity": {"storage": "10Gi"},
            "claimRef": {"namespace": "shop", "name": "data"},
            "csi": {"driver": "ebs.csi.aws.com", "volumeHandle": "vol-0abc"},
            "nodeAffinity": {
                "required": {
                    "nodeSelectorTerms": [
                        {
                            "matchExpressions": [
                                {
                                    "key": "topology.kubernetes.io/zone",
                                    "operator": "In",
                                    "values": ["eu-west-1b"],
                                }
                            ]
                        }
                    ]
                }
            },
        },
        "status": {"phase": "Bound"},
    }
    t, _ = tools([("get|pv|", pv)])
    out = json.loads(t.get_pv("pv-1"))
    assert out["claim"] == "shop/data" and out["driver"] == "ebs.csi.aws.com"
    assert out["nodeAffinity"][0]["matchExpressions"][0]["values"] == ["eu-west-1b"]


def test_volumeattachments_list_errors_first_and_filter_by_node():
    items = {
        "items": [
            {
                "metadata": {"name": "va-ok"},
                "spec": {
                    "attacher": "ebs.csi.aws.com",
                    "nodeName": "n1",
                    "source": {"persistentVolumeName": "pv-1"},
                },
                "status": {"attached": True},
            },
            {
                "metadata": {"name": "va-bad"},
                "spec": {
                    "attacher": "ebs.csi.aws.com",
                    "nodeName": "n2",
                    "source": {"persistentVolumeName": "pv-2"},
                },
                "status": {
                    "attached": False,
                    "attachError": {"message": "VolumeInUse: vol-0abc is attached to i-1"},
                },
            },
        ]
    }
    t, _ = tools([("volumeattachments", items)])
    out = json.loads(t.list_volumeattachments())
    assert [a["name"] for a in out["attachments"]] == ["va-bad", "va-ok"]
    assert "VolumeInUse" in out["attachments"][0]["attachError"]
    assert [a["name"] for a in json.loads(t.list_volumeattachments("n1"))["attachments"]] == [
        "va-ok"
    ]
    with pytest.raises(ValueError):
        t.list_volumeattachments("bad node")


def test_get_configmap_returns_key_names_and_sizes_never_values():
    cm = {"data": {"app.conf": "password=hunter2", "x": ""}, "binaryData": {"blob": "AAAA"}}
    t, _ = tools([("configmap", cm)])
    raw = t.get_configmap("shop", "cfg")
    out = json.loads(raw)
    assert out["keys"] == {"app.conf": 16, "x": 0} and out["binaryKeys"] == ["blob"]
    assert "hunter2" not in raw and "AAAA" not in raw


def test_missing_configmap_is_an_error_the_agent_can_report():
    t, _ = tools([])
    with pytest.raises(KubectlError, match="NotFound"):
        t.get_configmap("shop", "missing")


def test_statefulset_daemonset_cronjob():
    sts = {
        "metadata": {"generation": 2},
        "spec": {"replicas": 3, "volumeClaimTemplates": [{"metadata": {"name": "data"}}]},
        "status": {"observedGeneration": 2, "readyReplicas": 1, "updateRevision": "db-2"},
    }
    ds = {
        "metadata": {"generation": 1},
        "spec": {"template": {"spec": {"nodeSelector": {"disk": "ssd"}}}},
        "status": {"desiredNumberScheduled": 3, "numberReady": 2, "numberMisscheduled": 1},
    }
    cj = {
        "spec": {"schedule": "*/5 * * * *", "suspend": True},
        "status": {"active": [{"name": "nightly-123"}], "lastScheduleTime": "t"},
    }
    t, _ = tools([("statefulset", sts), ("daemonset", ds), ("cronjob", cj)])
    s = json.loads(t.get_statefulset("shop", "db"))
    assert s["desired"] == 3 and s["ready"] == 1 and s["volumeClaimTemplates"] == ["data"]
    d = json.loads(t.get_daemonset("shop", "agent"))
    assert d["desired"] == 3 and d["ready"] == 2 and d["misscheduled"] == 1
    assert d["nodeSelector"] == {"disk": "ssd"}
    c = json.loads(t.get_cronjob("shop", "nightly"))
    assert c["suspend"] is True and c["active"] == ["nightly-123"]


# ---- owner_of follows the whole chain --------------------------------------------------------------
def owners(*refs):
    return {
        "metadata": {
            "ownerReferences": [{"kind": k, "name": n, "controller": True} for k, n in refs]
        }
    }


def test_owner_of_pod_to_deployment_statefulset_daemonset():
    t, _ = tools(
        [
            ("get|pod|web-1", owners(("ReplicaSet", "web-abc"))),
            ("get|rs|web-abc", owners(("Deployment", "web"))),
            ("get|pod|db-0", owners(("StatefulSet", "db"))),
            ("get|pod|agent-x", owners(("DaemonSet", "agent"))),
            ("get|pod|bare", {"metadata": {}}),
        ]
    )
    assert (
        t.owner_of("shop", "web-1")
        == "pod web-1 is owned by Deployment web (via ReplicaSet web-abc)"
    )
    assert t.owner_of("shop", "db-0") == "pod db-0 is owned by StatefulSet db"
    assert t.owner_of("shop", "agent-x") == "pod agent-x is owned by DaemonSet agent"
    assert t.owner_of("shop", "bare") == "pod bare has no owner (bare pod)"


def test_owner_of_pod_to_job_to_cronjob_and_from_a_job_directly():
    t, _ = tools(
        [
            ("get|pod|nightly-1-p", owners(("Job", "nightly-1"))),
            ("get|job|nightly-1", owners(("CronJob", "nightly"))),
            ("get|job|adhoc", {"metadata": {}}),
        ]
    )
    assert (
        t.owner_of("shop", "nightly-1-p")
        == "pod nightly-1-p is owned by CronJob nightly (via Job nightly-1)"
    )
    assert (
        t.owner_of("shop", "nightly-1", kind="job") == "job nightly-1 is owned by CronJob nightly"
    )
    assert t.owner_of("shop", "adhoc", kind="job") == "job adhoc has no owner (bare job)"
    with pytest.raises(ValueError, match="kind"):
        t.owner_of("shop", "x", kind="node")


def test_owner_of_standalone_replicaset_and_job_say_so():
    t, _ = tools(
        [
            ("get|pod|p1", owners(("ReplicaSet", "rs1"))),
            ("get|rs|rs1", {"metadata": {}}),
            ("get|pod|p2", owners(("Job", "j1"))),
            ("get|job|j1", {"metadata": {}}),
        ]
    )
    assert t.owner_of("shop", "p1") == "pod p1 is owned by ReplicaSet rs1 (no Deployment)"
    assert t.owner_of("shop", "p2") == "pod p2 is owned by Job j1 (no CronJob)"


# ---- upgraded tools --------------------------------------------------------------------------------
def test_pod_logs_container_previous_and_tail_lines():

    class K(Router):
        def __call__(self, args):
            self.calls.append(args)
            return "line"

    k = K([])
    tt = K8sTools(k)
    tt.pod_logs("shop", "web-1", container="app", previous=True, tail_lines=50)
    a = k.calls[-1]
    assert a[:2] == ["logs", "web-1"] and "-c" in a and a[a.index("-c") + 1] == "app"
    assert "--previous" in a and a[a.index("--tail") + 1] == "50"


def test_endpointslices_by_service_by_selector_or_both():
    t, r = tools([("endpointslices", {"items": []})])
    t.list_endpointslices("shop", "web")
    assert r.calls[-1][r.calls[-1].index("-l") + 1] == "kubernetes.io/service-name=web"
    t.list_endpointslices("shop", label_selector="app=web")
    assert r.calls[-1][r.calls[-1].index("-l") + 1] == "app=web"
    t.list_endpointslices("shop", "web", "app=web")
    assert r.calls[-1][r.calls[-1].index("-l") + 1] == "kubernetes.io/service-name=web,app=web"
    n = len(r.calls)
    with pytest.raises(ValueError, match="service or a label_selector"):
        t.list_endpointslices("shop")
    with pytest.raises(ValueError, match="label_selector"):
        t.list_endpointslices("shop", "web", "app in (a,b)")
    assert len(r.calls) == n


def test_list_pods_label_selector_is_validated():
    t, r = tools([("get|pods", {"items": []})])
    t.list_pods("shop", "app=web")
    assert "app=web" in r.calls[-1]
    with pytest.raises(ValueError, match="label_selector"):
        t.list_pods("shop", "app=web; rm -rf /")


# ---- list_workloads, certificate expiry fields, ReplicaSet creation time -----------------------------
def test_list_workloads_shows_replicas_requests_limits_and_selector():
    dep = {
        "items": [
            {
                "metadata": {"name": "web", "creationTimestamp": "2026-01-01T00:00:00Z"},
                "spec": {
                    "replicas": 1,
                    "selector": {"matchLabels": {"app": "web"}},
                    "template": {
                        "spec": {
                            "containers": [
                                {
                                    "name": "app",
                                    "image": "web:1",
                                    "resources": {
                                        "requests": {"cpu": "50m"},
                                        "limits": {"memory": "64Mi"},
                                    },
                                },
                                {"name": "side", "image": "side:1"},
                            ]
                        }
                    },
                },
                "status": {"readyReplicas": 1},
            }
        ]
    }
    ds = {
        "items": [
            {
                "metadata": {"name": "agent"},
                "spec": {"template": {"spec": {"containers": []}}},
                "status": {"desiredNumberScheduled": 3, "numberReady": 2},
            }
        ]
    }
    t, _ = tools([("deployments", dep), ("statefulsets", {"items": []}), ("daemonsets", ds)])
    out = json.loads(t.list_workloads("shop"))
    web, agent = out["workloads"]
    assert (web["kind"], web["desired"], web["ready"], web["selector"]) == (
        "Deployment",
        1,
        1,
        {"app": "web"},
    )
    assert (
        web["containers"][0]["requests"] == {"cpu": "50m"} and web["containers"][1]["limits"] == {}
    )
    assert (agent["kind"], agent["desired"], agent["ready"]) == ("DaemonSet", 3, 2)


def test_list_workloads_respects_the_namespace_allowlist():
    t, r = tools([], allowed_namespaces={"shop"})
    with pytest.raises(ValueError, match="not allowed"):
        t.list_workloads("kube-system")
    assert r.calls == []


def test_certificates_report_when_they_expire():
    certs = {
        "items": [
            {
                "metadata": {"name": "web-tls"},
                "status": {
                    "notAfter": "2027-01-01T00:00:00Z",
                    "renewalTime": "2026-12-01T00:00:00Z",
                    "conditions": [],
                },
            }
        ]
    }
    t, _ = tools([("certificates.cert-manager.io", certs)], allowed_namespaces={"shop"})
    row = json.loads(t.list_custom_resources("certificates.cert-manager.io", "shop"))["items"][0]
    assert row["notAfter"] == "2027-01-01T00:00:00Z" and row["renewalTime"].startswith("2026-12-01")


def test_replicasets_report_their_creation_time():
    rs = {
        "items": [
            {
                "metadata": {
                    "name": "web-1",
                    "creationTimestamp": "2026-12-07T10:00:00Z",
                    "ownerReferences": [{"kind": "Deployment", "name": "web"}],
                },
                "spec": {"template": {"spec": {"containers": [{"image": "web:2"}]}}},
                "status": {},
            }
        ]
    }
    t, _ = tools([("get|rs", rs)])
    assert json.loads(t.list_replicasets("shop", "web"))[0]["created"] == "2026-12-07T10:00:00Z"
