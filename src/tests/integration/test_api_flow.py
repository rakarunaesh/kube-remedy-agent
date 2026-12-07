"""alert -> graph -> approval -> apply, driven through the HTTP API with the stub backend."""

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

from sqlalchemy import text

from core.config import settings
from core.db import engine

H = {"X-API-Key": settings.api_key}
FIRING = json.loads((Path(__file__).parents[2] / "samples/alertmanager_firing.json").read_text())


def fire(client) -> str:
    r = client.post("/webhooks/alertmanager", json=FIRING, headers=H).json()
    return r["results"][0]["incident"]


def show(client, inc: str) -> dict:
    return client.get(f"/incidents/{inc}", headers=H).json()


def approve(client, inc: str, who="alice", hash_=None):
    h = hash_ or show(client, inc)["pending_approval"]["action_hash"]
    return client.post(
        f"/incidents/{inc}/approve",
        json={"action_hash": h},
        headers={**H, "X-Approver": who},
    )


def test_alert_pauses_for_approval_and_executes_nothing(client, stub):
    inc = fire(client)
    d = show(client, inc)
    assert d["status"] == "awaiting_approval"
    assert d["pending_approval"]["proposal"]["action"]["id"] == "rollout_restart"
    assert d["approval_deadline"] is not None
    assert stub.executions == []
    assert "approval_requested" in [e["event"] for e in d["audit"]]


def test_approve_executes_verifies_and_resolves(client, stub):
    inc = fire(client)
    assert approve(client, inc).status_code == 202
    d = show(client, inc)
    assert d["status"] == "resolved" and d["pending_approval"] is None
    assert len(stub.executions) == 1
    audit = {e["event"]: e for e in d["audit"]}
    assert audit["approval"]["actor"] == "alice" and audit["approval"]["detail"]["approved"]
    assert [e["seq"] for e in d["audit"]] == list(range(len(d["audit"])))  # no gaps/dupes


def test_second_approval_is_conflict(client, stub):
    inc = fire(client)
    h = show(client, inc)["pending_approval"]["action_hash"]
    assert approve(client, inc, hash_=h).status_code == 202
    assert approve(client, inc, hash_=h).status_code == 409
    assert len(stub.executions) == 1


def test_wrong_hash_is_rejection(client, stub):
    inc = fire(client)
    approve(client, inc, hash_="deadbeefdeadbeef")
    d = show(client, inc)
    assert d["status"] == "escalated" and stub.executions == []


def test_reject_escalates(client, stub):
    inc = fire(client)
    r = client.post(f"/incidents/{inc}/reject", json={"reason": "not now"}, headers=H)
    assert r.status_code == 202
    assert show(client, inc)["status"] == "escalated" and stub.executions == []


def test_reject_with_guidance_replans_then_approve(client, stub):
    inc = fire(client)
    client.post(f"/incidents/{inc}/reject", json={"guidance": "try a smaller change"}, headers=H)
    d = show(client, inc)
    assert d["status"] == "awaiting_approval"  # a new proposal is waiting
    assert any("try a smaller change" in f for fb in stub.feedback_seen for f in fb)
    assert approve(client, inc).status_code == 202
    assert show(client, inc)["status"] == "resolved" and len(stub.executions) == 1


def test_expired_approval_is_not_executed(client, stub):
    inc = fire(client)
    h = show(client, inc)["pending_approval"]["action_hash"]
    past = datetime.now(UTC) - timedelta(minutes=1)
    with engine.begin() as c:
        c.execute(
            text("UPDATE incidents SET approval_deadline=:t WHERE id=:i"), {"t": past, "i": inc}
        )
    assert approve(client, inc, hash_=h).status_code == 410
    assert show(client, inc)["status"] == "escalated" and stub.executions == []


def test_unknown_incident_404(client):
    r = client.post("/incidents/inc-9999/approve", json={"action_hash": "x"}, headers=H)
    assert r.status_code == 404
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
