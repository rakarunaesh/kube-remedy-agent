"""alert -> graph -> report with a recommended fix, driven through the HTTP API with the stub backend."""

import json
from pathlib import Path

from core.config import settings

H = {"X-API-Key": settings.api_key}
FIRING = json.loads((Path(__file__).parents[2] / "samples/alertmanager_firing.json").read_text())


def fire(client) -> str:
    r = client.post("/webhooks/alertmanager", json=FIRING, headers=H).json()
    return r["results"][0]["incident"]


def show(client, inc: str) -> dict:
    return client.get(f"/incidents/{inc}", headers=H).json()


def test_alert_produces_a_report_and_changes_nothing(client, stub):
    inc = fire(client)
    d = show(client, inc)
    assert d["status"] == "rca_only"
    assert "report_rca_only" in [e["event"] for e in d["audit"]]
    assert [e["seq"] for e in d["audit"]] == list(range(len(d["audit"])))  # no gaps/dupes
    for gone in ("pending_approval", "approval_deadline"):
        assert gone not in d


def test_the_recommended_fix_is_returned_as_text_to_run(client, stub):
    inc = fire(client)
    rep = client.get(f"/incidents/{inc}/report", headers=H).json()
    assert rep["recommendation"]["id"] == "set_resources"
    assert rep["fix"]["commands"] and rep["fix"]["commands"][0].startswith("kubectl set resources")
    assert "policy" not in rep and "approval_deadline" not in rep


def test_there_is_no_approve_or_reject_route(client):
    inc = fire(client)
    for verb in ("approve", "reject"):
        r = client.post(f"/incidents/{inc}/{verb}", json={}, headers=H)
        assert r.status_code in (404, 405)


def test_unknown_incident_404(client):
    assert client.get("/incidents/inc-9999", headers=H).status_code == 404


def test_report_includes_a_structured_rca(client):
    inc = fire(client)
    rep = client.get(f"/incidents/{inc}/report", headers=H).json()
    rca = rep["rca"]
    assert set(rca) >= {
        "status",
        "root_cause_code",
        "summary",
        "evidence_ids",
        "affected_resources",
        "confidence",
        "recommended_action",
        "risk",
        "verification_steps",
        "gaps",
    }
    assert rca["status"] in {"diagnosed", "inconclusive", "no_fault"}
    known = {e["id"] for e in rep["evidence"]}
    assert set(rca["evidence_ids"]) <= known  # the RCA only cites evidence that exists
