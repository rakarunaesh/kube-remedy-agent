from core.collector import make_collect
from core.triage import load_playbooks
from tests.fakes import FakeK8s

BOOKS = load_playbooks()


class FakeStore:
    def __init__(self):
        self.saved = []

    def save(self, incident_id, attempt, items):
        self.saved.append((incident_id, attempt, items))


def state(playbook="oom", **labels):
    base = {"alertname": "ContainerOOMKilled", "namespace": "shop", "pod": "checkout-abc"}
    return {
        "incident_id": "inc-1",
        "attempts": 2,
        "playbook": playbook,
        "alert": {"labels": {**base, **labels}},
    }


def test_collects_in_playbook_order_with_caps_and_redaction_and_stores_raw():
    store = FakeStore()
    ev = make_collect(FakeK8s(), BOOKS, store)(state())
    assert [e["source"] for e in ev] == [
        "owner",
        "pod",
        "describe",
        "events",
        "previous_logs",
        "log_signals",
        "top",
    ]
    assert [e["id"] for e in ev] == [f"ev-{i}" for i in range(1, 8)]
    logs = next(e for e in ev if e["source"] == "previous_logs")
    assert logs["truncated"] and logs["tokens_est"] < 900 and "log 4999" in logs["summary"]
    assert all("hunter2" not in e["summary"] for e in ev)
    ((inc, attempt, raw),) = store.saved
    assert (inc, attempt) == ("inc-1", 2)
    assert all("hunter2" not in r.content for r in raw) and any(
        len(r.content) > 20_000 for r in raw
    )


def test_a_failing_source_becomes_evidence_not_a_crash():
    ev = make_collect(FakeK8s(fail={"events"}), BOOKS)(state())
    bad = next(e for e in ev if e["source"] == "events")
    assert bad["error"] and "failed" in bad["summary"] and "boom" in bad["summary"]
    assert len(ev) == 7


def test_missing_labels_are_reported_as_evidence():
    ev = make_collect(FakeK8s(), BOOKS)(state(pod=""))
    assert all(e["error"] and "no pod" in e["summary"] for e in ev)


def test_deployment_level_alert_uses_the_deployment_collector():
    s = state(
        "no_replicas", alertname="DeploymentNoAvailableReplicas", pod="", deployment="checkout"
    )
    ev = make_collect(FakeK8s(), BOOKS)(s)
    assert [e["source"] for e in ev] == ["deployment", "replicasets"]
    assert not any(e["error"] for e in ev)


def test_service_and_pvc_alerts_use_the_new_collectors():
    book = load_playbooks()
    svc = state("service_no_endpoints", alertname="ServiceNoEndpoints", pod="", service="web")
    ev = make_collect(FakeK8s(), book)(svc)
    assert [e["source"] for e in ev] == ["service", "endpoints", "pods", "networkpolicies"]
    pvc = state("pvc_pending", alertname="KubePersistentVolumeClaimPending", pod="")
    pvc["alert"]["labels"]["persistentvolumeclaim"] = "data"
    assert [e["source"] for e in make_collect(FakeK8s(), book)(pvc)] == ["pvc"]


def test_quota_hpa_and_job_alerts_use_their_collectors():
    book = load_playbooks()
    quota = state("quota_exceeded", alertname="KubeQuotaExceeded", pod="")
    assert [e["source"] for e in make_collect(FakeK8s(), book)(quota)] == [
        "quota",
        "namespace_events",
    ]
    hpa = state("hpa_trouble", alertname="KubeHpaMaxedOut", pod="", horizontalpodautoscaler="web")
    assert [e["source"] for e in make_collect(FakeK8s(), book)(hpa)] == ["hpa", "namespace_events"]
    job = state("job_failed", alertname="KubeJobFailed", pod="", job_name="nightly")
    assert [e["source"] for e in make_collect(FakeK8s(), book)(job)] == [
        "job",
        "pods",
        "namespace_events",
    ]


def test_missing_target_label_becomes_failed_evidence_not_a_crash():
    ev = make_collect(FakeK8s(), BOOKS)(
        state("service_no_endpoints", alertname="ServiceNoEndpoints", pod="")
    )
    assert ev[0]["error"] and "no service/namespace label" in ev[0]["summary"]


def test_unknown_playbook_uses_generic():
    ev = make_collect(FakeK8s(), BOOKS)(state(playbook="does-not-exist"))
    assert ev[0]["source"] == "owner"


def test_every_alert_in_the_shipped_rules_reaches_a_specific_playbook():
    """A bug found in Phase 2: KubePodImagePullBackOff, KubePodEvicted and node alerts fell to `generic`."""
    import re
    from pathlib import Path

    from core.triage import triage

    rules = (Path(__file__).parents[3] / "deploy/alertmanager/prometheus-rule.yaml").read_text()
    book = load_playbooks()
    for name in re.findall(r"- alert: (\w+)", rules):
        assert triage({"labels": {"alertname": name}}, book) != "generic", name
    for name, want in {
        "KubeNodeNotReady": "node_not_ready",
        "KubeStatefulSetReplicasMismatch": "statefulset_stuck",
        "CPUThrottlingHigh": "cpu_throttling",
        "KubeDeploymentRolloutStuck": "rollout_stuck",
    }.items():
        assert triage({"labels": {"alertname": name}}, book) == want


def test_cluster_scoped_collectors_need_no_namespace_but_namespaced_ones_still_do():
    class K(FakeK8s):
        def get_node_conditions(self, node):
            return f"Ready=False {node} kubelet stopped posting"

        def list_nodes(self):
            return "node-1 NotReady"

    ev = make_collect(K(), load_playbooks())(
        {
            "incident_id": "n1",
            "playbook": "node_not_ready",
            "alert": {"labels": {"alertname": "KubeNodeNotReady", "node": "worker-2"}},
        }
    )
    assert [e["source"] for e in ev] == ["node", "nodes", "volumeattachments"]
    assert "worker-2" in ev[0]["summary"] and not ev[0].get("error") and not ev[1].get("error")


def test_pasted_logs_become_evidence_and_signals_even_when_the_cluster_is_unreachable():
    class Down(FakeK8s):
        def __getattribute__(self, name):
            if name.startswith(("get_", "list_", "pod_", "describe_", "owner_", "top_")):
                raise ConnectionError("no cluster")
            return super().__getattribute__(name)

    s = state()
    s["alert"]["pasted_logs"] = (
        "2026-12-09T10:00:00Z ERROR dial tcp: lookup db.shop.svc: no such host"
    )
    ev = make_collect(Down(), BOOKS)(s)
    by = {e["source"]: e for e in ev}
    assert by["owner"]["error"]  # the cluster was down
    assert "no such host" in by["pasted_logs"]["summary"] and not by["pasted_logs"]["error"]
    assert "dns_failure" in by["pasted_log_signals"]["summary"]
    assert "line 1" in by["pasted_log_signals"]["summary"]
