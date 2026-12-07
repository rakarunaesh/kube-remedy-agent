import json

from cli.main import render_actions, render_approval, render_report

SVC = json.dumps({"type": "ClusterIP", "selector": {"app": "wrong-label"}})
REP = {
    "causes": [{"category": "service_selector_mismatch", "cause": "x", "evidence_refs": ["ev-1"]}],
    "evidence": [{"id": "ev-1", "source": "service", "summary": SVC}],
}
PENDING = {
    "action_hash": "abc123",
    "proposal": {
        "action": {
            "id": "patch_service_selector",
            "risk": "low",
            "rollback": "restore",
            "params": {
                "namespace": "chaos-lab",
                "service": "web",
                "selector": "app=web,pod-template-hash=7887",
            },
        },
        "citations": ["ev-1"],
        "rationale": "pods are labelled app=web",
    },
}


def inc(status, audit=()):
    return {
        "id": "inc-1",
        "status": status,
        "namespace": "chaos-lab",
        "service": "web",
        "approval_deadline": "2026-12-05T17:00:00Z",
        "pending_approval": PENDING,
        "audit": list(audit),
    }


def test_approval_shows_the_before_and_after_and_the_commands():
    text = "\n".join(render_approval(inc("awaiting_approval"), REP, PENDING))
    assert "now:  app=wrong-label" in text
    assert "app=web, pod-template-hash=7887" in text
    assert "kubeops approve inc-1 --hash abc123" in text and "kubeops reject inc-1" in text
    assert "nothing is" in text and "restarted" in text


def test_approval_warns_about_a_generated_label():
    text = "\n".join(render_approval(inc("awaiting_approval"), REP, PENDING))
    assert "WARNING" in text and "pod-template-hash" in text


def test_approval_survives_missing_service_evidence():
    text = "\n".join(render_approval(inc("awaiting_approval"), {"evidence": []}, PENDING))
    assert "(not captured)" in text


def test_actions_summary_names_who_approved_and_the_outcome():
    audit = [
        {"actor": "agent", "event": "triage", "ts": "2026-12-05T16:00:00", "detail": {}},
        {
            "actor": "agent",
            "event": "propose",
            "ts": "2026-12-05T16:00:01",
            "detail": {"action": "patch_service_selector", "attempt": 1},
        },
        {
            "actor": "alice",
            "event": "approval",
            "ts": "2026-12-05T16:01:00",
            "detail": {"approved": True},
        },
        {
            "actor": "agent",
            "event": "execute",
            "ts": "2026-12-05T16:01:01",
            "detail": {"action": "patch_service_selector", "ok": True},
        },
        {
            "actor": "code",
            "event": "verify",
            "ts": "2026-12-05T16:01:03",
            "detail": {"healthy": True},
        },
    ]
    text = "\n".join(render_actions(inc("resolved", audit)))
    assert "alice" in text and "APPROVED" in text and "verified: healthy" in text
    assert "triage" not in text  # internal steps are left out
    assert "RESOLVED" in text


def test_a_rejection_and_an_expiry_are_shown_as_not_executed():
    audit = [
        {
            "actor": "bob",
            "event": "approval",
            "ts": "x",
            "detail": {"approved": False, "reason": "action_hash mismatch"},
        }
    ]
    text = "\n".join(render_actions(inc("escalated", audit)))
    assert "NOT approved" in text and "ESCALATED" in text


def test_report_has_no_actions_section_before_anything_happened():
    assert "ACTIONS" not in render_report(inc("rca_only"), REP)
