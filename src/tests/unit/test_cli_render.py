from cli.main import render_actions, render_fix, render_report

REP = {
    "causes": [{"category": "oom_killed", "cause": "x", "evidence_refs": ["ev-1"]}],
    "evidence": [{"id": "ev-1", "source": "pod", "summary": "OOMKilled"}],
    "recommendation": {"id": "set_resources", "risk": "low", "rollback": "kubectl rollout undo"},
    "rationale": "Deployment shop/web was OOMKilled at 128Mi",
    "fix": {
        "commands": ["kubectl set resources deployment/web -n shop --limits=memory=512Mi"],
        "verify": ["kubectl rollout status deployment/web -n shop --timeout=120s"],
    },
}


def inc(status, audit=()):
    return {"id": "inc-1", "status": status, "audit": list(audit)}


def test_the_fix_is_shown_as_text_to_run_and_marked_not_applied():
    text = "\n".join(render_fix(REP))
    assert "not applied" in text and "you run it" in text
    assert "kubectl set resources deployment/web -n shop --limits=memory=512Mi" in text
    assert "Rollback" in text and "rollout status" in text


def test_no_command_is_said_plainly():
    text = "\n".join(render_fix({"recommendation": {"id": "manual"}, "rationale": "fix the tag"}))
    assert "no command to run" in text and "fix the tag" in text


def test_actions_summary_and_outcome():
    audit = [
        {"actor": "agent", "event": "triage", "ts": "2026-12-05T16:00:00", "detail": {}},
        {
            "actor": "agent",
            "event": "propose",
            "ts": "2026-12-05T16:00:01",
            "detail": {"action": "set_resources", "attempt": 1},
        },
        {"actor": "agent", "event": "report_rca_only", "ts": "2026-12-05T16:00:02", "detail": {}},
    ]
    text = "\n".join(render_actions(inc("rca_only", audit)))
    assert "recommended set_resources" in text and "nothing was changed" in text
    assert "DIAGNOSED" in text and "triage" not in text


def test_report_has_no_actions_section_before_anything_happened():
    assert "ACTIONS" not in render_report(inc("rca_only"), REP)


def test_the_report_header_shows_severity_confidence_and_impact_decided_by_code():
    from core.report import summary

    state = {
        "alert": {"labels": {"severity": "warning"}},
        "causes": [{"category": "oom_killed", "confidence": 0.9}],
        "evidence": [
            {"summary": "log signals: 1\n[K8S_OOM_001] Container OOMKilled (suggests oom_killed)"}
        ],
    }
    sm = summary(state)
    assert (
        sm["severity"] == "HIGH" and sm["confidence_pct"] == 90 and sm["signature"] == "K8S_OOM_001"
    )
    text = render_report(inc("rca_only"), {**REP, "summary": sm})
    assert "Severity  HIGH   Confidence 90%" in text and "Signature K8S_OOM_001" in text
    assert "IMPACT" in text and "killed and restarted" in text
    assert summary({})["severity"] == "UNKNOWN"


def test_when_every_tool_failed_the_report_says_so_and_is_not_called_diagnosed():
    rep = {
        **REP,
        "rca": {"status": "inconclusive", "evidence_ids": []},
        "evidence": [
            {
                "id": "ev-1",
                "source": "pod",
                "kind": "pod",
                "error": True,
                "summary": "forbidden: namespace 'deployment.apps' is not allowed",
            },
            {
                "id": "ev-2",
                "source": "log_signals",
                "kind": "signals",
                "error": False,
                "summary": "no signature",
            },
        ],
    }
    text = render_report(
        inc(
            "rca_only",
            [
                {
                    "actor": "agent",
                    "event": "report_rca_only",
                    "detail": {},
                    "ts": "2026-01-01T10:00:00",
                }
            ],
        ),
        rep,
    )
    assert "COULD NOT READ THE CLUSTER" in text and "forbidden: namespace 'deployment.apps'" in text
    assert "INCONCLUSIVE" in text and "DIAGNOSED" not in text
