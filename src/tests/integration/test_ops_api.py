"""The read-only SRE reports over HTTP: auth, the database-backed ones, and the cluster-backed ones."""

import json
from datetime import UTC, datetime, timedelta

import pytest

from api.main import app
from api.runtime import get_reader
from core.config import settings
from core.db import SessionLocal
from core.models import AuditLog, Incident
from mcp_server.k8s.common import NamespaceNotAllowed

H = {"X-API-Key": settings.api_key}
NOW = datetime.now(UTC)


def add_incident(i, status, alert="PodCrashLooping", age_min=60, mins_to_fix=10, **kw):
    created = NOW - timedelta(minutes=age_min)
    with SessionLocal() as db:
        db.add(
            Incident(
                id=f"inc-{i:04d}",
                fingerprint=f"fp{i}",
                alert={"labels": {"alertname": alert, "namespace": "shop"}},
                namespace="shop",
                service="web",
                playbook="crashloop",
                status=status,
                created_at=created,
                resolved_at=created + timedelta(minutes=mins_to_fix)
                if status == "resolved"
                else None,
                **kw,
            )
        )
        db.commit()


def add_audit(inc, seq, event, **detail):
    with SessionLocal() as db:
        db.add(
            AuditLog(incident_id=inc, seq=seq, actor="agent", event=event, detail=detail, ts=NOW)
        )
        db.commit()


# ---- database-backed -----------------------------------------------------------------------------
def test_stats_endpoint_reports_counts_and_time_to_resolve(client):
    add_incident(1, "resolved", mins_to_fix=10)
    add_incident(2, "resolved", mins_to_fix=30)
    add_incident(3, "escalated")
    add_incident(4, "resolved", age_min=60 * 24 * 30)  # outside a 7-day window
    s = client.get("/ops/stats?days=7", headers=H).json()
    assert s["total"] == 3 and s["resolved"] == 2 and s["needed_a_human"] == 1
    assert s["time_to_resolve_minutes"]["median"] == 20.0
    assert client.get("/ops/stats?days=60", headers=H).json()["total"] == 4


def test_handoff_lists_unfinished_work_with_what_was_tried(client):
    add_incident(1, "escalated", age_min=500)  # old but unfinished: still listed
    add_incident(2, "resolved", age_min=30)
    add_incident(3, "resolved", age_min=60 * 80)  # resolved long ago: not in a 24h window
    add_audit("inc-0001", 1, "triage", playbook="crashloop")
    add_audit("inc-0001", 2, "escalate", reason="no safe fix")
    h = client.get("/ops/handoff?hours=24", headers=H).json()
    assert [i["id"] for i in h["open"]] == ["inc-0001"]
    assert h["open"][0]["tried"] == ["triaged to playbook crashloop", "escalated: no safe fix"]
    assert [r["id"] for r in h["resolved_in_window"]] == ["inc-0002"]


def test_the_reports_validate_their_parameters(client):
    for path in (
        "/ops/stats?days=0",
        "/ops/stats?days=999",
        "/ops/handoff?hours=0",
        "/ops/handoff?hours=500",
    ):
        assert client.get(path, headers=H).status_code == 422, path


# ---- cluster-backed ------------------------------------------------------------------------------
class Reader:
    def __init__(self, fail=None):
        self.fail = fail

    def list_pods(self, ns, selector=""):
        if self.fail:
            raise self.fail
        return json.dumps(
            {"pods": [{"name": "oom", "phase": "Running", "ready": "0/1", "restarts": 50}]}
        )

    def get_pod(self, ns, name):
        return json.dumps({"containers": [{"state": {"waiting": {"reason": "CrashLoopBackOff"}}}]})

    def namespace_events(self, ns, limit=50, uid=""):
        return "no events"

    def get_resourcequota(self, ns):
        return json.dumps("no resource quotas")

    def list_nodes(self):
        return json.dumps({"nodes": []})

    def list_workloads(self, ns):
        return json.dumps({"workloads": []})

    def list_pdbs(self, ns):
        return json.dumps("no pod disruption budgets")

    def list_custom_resources(self, resource, ns=""):
        raise RuntimeError('the server doesn\'t have a resource type "certificates"')

    def list_replicasets(self, ns, dep):
        return "[]"


@pytest.fixture
def with_reader(client):
    def install(reader):
        app.dependency_overrides[get_reader] = lambda: reader

    yield install
    app.dependency_overrides.pop(get_reader, None)


def test_scan_endpoint_returns_findings_and_notes_what_was_skipped(client, with_reader):
    with_reader(Reader())
    rep = client.get("/ops/scan?namespace=shop", headers=H).json()
    assert rep["findings"][0]["problem"] == "CrashLoopBackOff" and rep["healthy"] is False
    assert rep["skipped"] == [{"check": "certs", "reason": "cert-manager is not installed"}]


def test_changes_endpoint_works_over_http(client, with_reader):
    with_reader(Reader())
    out = client.get("/ops/changes?namespace=shop&hours=6", headers=H).json()
    assert out["hours"] == 6 and out["changes"] == [] and out["limits"]


def test_a_namespace_the_server_may_not_read_is_403_not_an_empty_report(client, with_reader):
    with_reader(Reader(fail=NamespaceNotAllowed("namespace 'kube-system' is not allowed")))
    r = client.get("/ops/scan?namespace=kube-system", headers=H)
    assert r.status_code == 403 and "not allowed" in r.json()["detail"]


def test_a_down_cluster_is_502(client, with_reader):
    with_reader(Reader(fail=RuntimeError("MCP unavailable")))
    assert client.get("/ops/scan?namespace=shop", headers=H).status_code == 502


def test_without_a_cluster_reader_the_cluster_reports_say_why(client):
    r = client.get("/ops/scan?namespace=shop", headers=H)
    assert r.status_code == 503 and "BACKEND=live" in r.json()["detail"]


def test_bad_namespaces_are_rejected_before_any_cluster_call(client, with_reader):
    class Boom:
        def __getattr__(self, name):
            raise AssertionError("the cluster must not be touched")

    with_reader(Boom())
    for ns in ("Bad_NS", "a b", "x;y", "-a", ""):
        assert client.get(f"/ops/scan?namespace={ns}", headers=H).status_code == 422, ns


def test_all_four_reports_require_the_api_key(client):
    for path in ("/ops/scan?namespace=a", "/ops/changes?namespace=a", "/ops/stats", "/ops/handoff"):
        assert client.get(path).status_code == 401, path
