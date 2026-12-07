"""Namespace health sweep, with a fake reader returning real tool-output shapes."""

import json
from datetime import UTC, datetime, timedelta

import pytest

from core.sre.common import ScanError
from core.sre.sweep import scan
from mcp_server.k8s.common import NamespaceNotAllowed

NOW = datetime(2026, 12, 7, 12, 0, tzinfo=UTC)


def iso(days):
    return (NOW + timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")


class Reader:
    """Healthy by default; override one piece per test. A value that is an Exception is raised."""

    def __init__(self, **over):
        self.data = {
            "pods": {
                "count": 1,
                "pods": [{"name": "web-1", "phase": "Running", "ready": "1/1", "restarts": 0}],
            },
            "events": "no events",
            "quota": "no resource quotas",
            "nodes": {
                "count": 1,
                "nodes": [{"name": "n1", "ready": "True", "pressure": [], "unschedulable": False}],
            },
            "workloads": {"count": 1, "workloads": [good_workload()]},
            "pdbs": "no pod disruption budgets",
            "certs": {"count": 0, "items": []},
            "get_pod": {"containers": []},
        }
        self.data.update(over)

    def _get(self, key):
        v = self.data[key]
        if isinstance(v, Exception):
            raise v
        return v if isinstance(v, str) and key in ("events",) else json.dumps(v)

    def list_pods(self, ns, selector=""):
        return self._get("pods")

    def get_pod(self, ns, name):
        return self._get("get_pod")

    def namespace_events(self, ns, limit=50, uid=""):
        return self._get("events")

    def get_resourcequota(self, ns):
        return self._get("quota")

    def list_nodes(self):
        return self._get("nodes")

    def list_workloads(self, ns):
        return self._get("workloads")

    def list_pdbs(self, ns):
        return self._get("pdbs")

    def list_custom_resources(self, resource, ns=""):
        assert resource == "certificates.cert-manager.io"
        return self._get("certs")


def good_workload(**kw):
    return {
        "kind": "Deployment",
        "name": "web",
        "desired": 3,
        "ready": 3,
        "containers": [{"name": "app", "requests": {"cpu": "50m"}, "limits": {"memory": "128Mi"}}],
        **kw,
    }


def run(**over):
    return scan(Reader(**over), "shop", NOW)


def probs(rep, check=None):
    return [
        (f["severity"], f["resource"], f["problem"])
        for f in rep["findings"]
        if check in (None, f["check"])
    ]


def test_a_healthy_namespace_has_no_findings_and_every_check_ran():
    rep = run()
    assert rep["findings"] == [] and rep["healthy"] is True and rep["skipped"] == []
    assert rep["checked"] == ["pods", "events", "quota", "nodes", "workloads", "pdbs", "certs"]


def test_crashing_pod_is_high_with_the_reason_from_its_container_state():
    rep = run(
        pods={"pods": [{"name": "oom", "phase": "Running", "ready": "0/1", "restarts": 114}]},
        get_pod={"containers": [{"state": {"waiting": {"reason": "CrashLoopBackOff"}}}]},
    )
    assert probs(rep, "pods") == [("high", "Pod oom", "CrashLoopBackOff")]
    assert rep["healthy"] is False


def test_pod_problems_by_phase_and_restart_thresholds():
    rep = run(
        pods={
            "pods": [
                {"name": "pending", "phase": "Pending", "ready": "0/1", "restarts": 0},
                {"name": "flappy", "phase": "Running", "ready": "1/1", "restarts": 4},
                {"name": "very-flappy", "phase": "Running", "ready": "1/1", "restarts": 12},
                {"name": "job-done", "phase": "Succeeded", "ready": "0/1", "restarts": 0},
                {"name": "fine", "phase": "Running", "ready": "2/2", "restarts": 2},
            ]
        }
    )
    got = {r: s for s, r, _ in probs(rep, "pods")}
    assert got == {"Pod pending": "high", "Pod flappy": "medium", "Pod very-flappy": "high"}


def test_image_pull_failure_reason_is_reported():
    rep = run(
        pods={"pods": [{"name": "bad", "phase": "Pending", "ready": "0/1", "restarts": 0}]},
        get_pod={"containers": [{"state": {"waiting": {"reason": "ImagePullBackOff"}}}]},
    )
    assert probs(rep, "pods")[0][2] == "ImagePullBackOff"


def test_warning_events_are_grouped_and_counted_normal_events_ignored():
    ev = (
        "2026-12-07T11:00:00Z Warning BackOff Pod/web-1: Back-off restarting failed container\n"
        "2026-12-07T11:01:00Z Warning BackOff Pod/web-1: Back-off restarting failed container\n"
        "2026-12-07T11:02:00Z Warning FailedScheduling Pod/job-1: 0/3 nodes available\n"
        "2026-12-07T11:03:00Z Normal Pulled Pod/web-1: image present"
    )
    rep = run(events=ev)
    assert probs(rep, "events") == [
        ("medium", "Pod/web-1", "BackOff x2"),
        ("medium", "Pod/job-1", "FailedScheduling x1"),
    ]


def test_quota_at_its_limit_is_high():
    rep = run(
        quota=[{"name": "q", "hard": {"pods": "10"}, "used": {"pods": "10"}, "at_limit": ["pods"]}]
    )
    assert probs(rep, "quota") == [("high", "ResourceQuota q", "pods at its limit")]


def test_node_not_ready_pressure_and_cordon():
    nodes = {
        "nodes": [
            {"name": "a", "ready": "False", "pressure": [], "unschedulable": False},
            {"name": "b", "ready": "True", "pressure": ["DiskPressure"], "unschedulable": False},
            {"name": "c", "ready": "True", "pressure": [], "unschedulable": True},
        ]
    }
    assert probs(run(nodes=nodes), "nodes") == [
        ("high", "Node a", "not Ready"),
        ("medium", "Node b", "under pressure"),
        ("low", "Node c", "cordoned (unschedulable)"),
    ]


def test_workload_unready_single_replica_and_missing_requests_and_limits():
    wl = [
        good_workload(name="down", desired=2, ready=0),
        good_workload(name="partial", desired=3, ready=2),
        good_workload(name="solo", desired=1, ready=1),
        good_workload(name="bare", containers=[{"name": "app", "requests": {}, "limits": {}}]),
        {
            "kind": "DaemonSet",
            "name": "agent",
            "desired": 3,
            "ready": 3,
            "containers": [good_workload()["containers"][0]],
        },
    ]
    rep = run(workloads={"workloads": wl})
    got = {(s, r, p) for s, r, p in probs(rep)}
    assert ("high", "Deployment down", "0/2 replicas ready") in got
    assert ("medium", "Deployment partial", "2/3 replicas ready") in got
    assert ("low", "Deployment solo", "single replica") in got
    assert ("medium", "Deployment bare", "no resource requests") in got
    assert ("low", "Deployment bare", "no memory limit") in got
    assert not [g for g in got if "agent" in g[1]]  # a healthy DaemonSet is not flagged


def test_pdb_that_blocks_a_drain_is_flagged_but_one_with_room_is_not():
    pdbs = [
        {"name": "tight", "disruptionsAllowed": 0, "currentHealthy": 2, "desiredHealthy": 2},
        {"name": "roomy", "disruptionsAllowed": 1, "currentHealthy": 3, "desiredHealthy": 2},
        {"name": "empty", "disruptionsAllowed": 0, "currentHealthy": 0, "desiredHealthy": 1},
    ]
    assert probs(run(pdbs=pdbs), "pdbs") == [
        ("medium", "PodDisruptionBudget tight", "allows 0 disruptions")
    ]


@pytest.mark.parametrize(
    ("days", "severity", "text"),
    [
        (-1, "high", "EXPIRED"),
        (2, "high", "expires in 2 days"),
        (10, "medium", "expires in 10 days"),
    ],
)
def test_certificate_expiry_thresholds(days, severity, text):
    cert = {
        "name": "web-tls",
        "conditions": [{"type": "Ready", "status": "True"}],
        "notAfter": iso(days),
    }
    assert probs(run(certs={"items": [cert]}), "certs") == [(severity, "Certificate web-tls", text)]


def test_a_certificate_far_from_expiry_and_ready_is_fine_and_not_ready_is_high():
    ok = {"name": "ok", "conditions": [{"type": "Ready", "status": "True"}], "notAfter": iso(60)}
    bad = {
        "name": "bad",
        "conditions": [{"type": "Ready", "status": "False", "message": "issuer not found"}],
    }
    assert probs(run(certs={"items": [ok, bad]}), "certs") == [
        ("high", "Certificate bad", "not Ready")
    ]


def test_cert_manager_not_installed_is_skipped_not_an_error():
    rep = run(certs=RuntimeError('error: the server doesn\'t have a resource type "certificates"'))
    assert rep["skipped"] == [{"check": "certs", "reason": "cert-manager is not installed"}]
    assert "certs" not in rep["checked"] and rep["findings"] == []


def test_one_failing_check_is_skipped_and_the_rest_still_run():
    rep = run(quota=RuntimeError("boom"), nodes={"nodes": [{"name": "a", "ready": "False"}]})
    assert [s["check"] for s in rep["skipped"]] == ["quota"]
    assert probs(rep, "nodes") == [("high", "Node a", "not Ready")]


@pytest.mark.parametrize(
    ("exc", "kind"),
    [(NamespaceNotAllowed("nope"), "forbidden"), (ValueError("invalid namespace"), "invalid")],
)
def test_an_unreadable_namespace_is_an_error_not_an_empty_report(exc, kind):
    with pytest.raises(ScanError) as e:
        run(pods=exc)
    assert e.value.kind == kind


def test_findings_are_sorted_most_severe_first_and_counted():
    rep = run(
        nodes={"nodes": [{"name": "c", "ready": "True", "unschedulable": True}]},
        quota=[{"name": "q", "hard": {"pods": "1"}, "used": {"pods": "1"}, "at_limit": ["pods"]}],
        pods={"pods": [{"name": "p", "phase": "Running", "ready": "1/1", "restarts": 5}]},
    )
    sev = [f["severity"] for f in rep["findings"]]
    assert sev == sorted(sev, key={"high": 0, "medium": 1, "low": 2}.get)
    assert rep["counts"] == {"high": 1, "medium": 1, "low": 1}
