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
        "top",
    ]
    assert [e["id"] for e in ev] == [f"ev-{i}" for i in range(1, 7)]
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
    assert len(ev) == 6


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
    assert [e["source"] for e in make_collect(FakeK8s(), book)(job)] == ["job", "namespace_events"]


def test_missing_target_label_becomes_failed_evidence_not_a_crash():
    ev = make_collect(FakeK8s(), BOOKS)(
        state("service_no_endpoints", alertname="ServiceNoEndpoints", pod="")
    )
    assert ev[0]["error"] and "no service/namespace label" in ev[0]["summary"]


def test_unknown_playbook_uses_generic():
    ev = make_collect(FakeK8s(), BOOKS)(state(playbook="does-not-exist"))
    assert ev[0]["source"] == "owner"
