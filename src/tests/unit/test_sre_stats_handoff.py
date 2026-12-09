"""Incident statistics and on-call handoff, from incident rows and the audit trail."""

from datetime import UTC, datetime, timedelta

from cli.reports import render_stats
from core.sre.handoff import build_handoff, tried
from core.sre.stats import incident_stats

NOW = datetime(2026, 12, 7, 12, 0, tzinfo=UTC)


def row(
    i,
    status="resolved",
    alert="PodCrashLooping",
    ns="shop",
    svc="web",
    mins_to_fix=10,
    age_min=60,
    **kw,
):
    created = NOW - timedelta(minutes=age_min)
    return {
        "id": f"inc-{i:04d}",
        "status": status,
        "alertname": alert,
        "namespace": ns,
        "service": svc,
        "playbook": "crashloop",
        "severity": "warning",
        "created_at": created,
        "resolved_at": created + timedelta(minutes=mins_to_fix) if status == "resolved" else None,
        "cost_usd": 0.02,
        "tokens": 2400,
        **kw,
    }


# ---- stats ---------------------------------------------------------------------------------------
def test_stats_counts_time_to_resolve_and_human_involvement():
    rows = [row(1, mins_to_fix=5), row(2, mins_to_fix=15), row(3, mins_to_fix=60)] + [
        row(4, "escalated", alert="DiskFull", svc="db"),
        row(5, "rca_only", alert="OOM", svc="api"),
    ]
    s = incident_stats(rows, 7)
    assert s["total"] == 5 and s["resolved"] == 3 and s["by_status"]["escalated"] == 1
    assert s["time_to_resolve_minutes"] == {"n": 3, "median": 15.0, "p90": 60.0}
    assert s["needed_a_human"] == 1 and s["needed_a_human_pct"] == 20
    assert s["cost_usd"] == 0.1


def test_open_incidents_do_not_count_toward_time_to_resolve():
    s = incident_stats([row(1, "rca_only"), row(2, "running")], 7)
    assert s["time_to_resolve_minutes"] == {"n": 0, "median": None, "p90": None}


def test_recurring_means_the_same_alert_in_the_same_place_twice_or_more():
    rows = [row(1), row(2), row(3), row(4, svc="other"), row(5, alert="OOM", svc="web")]
    rec = incident_stats(rows, 7)["recurring"]
    assert [(r["alert"], r["where"], r["count"]) for r in rec] == [
        ("PodCrashLooping", "shop/web", 3)
    ]


def test_alerts_that_fire_often_and_never_get_fixed_are_called_out():
    rows = [row(i, "escalated", alert="NoisyAlert", svc=f"s{i}") for i in range(1, 5)]
    rows += [row(10 + i, alert="GoodAlert") for i in range(3)]  # fires 3x but gets fixed
    never = incident_stats(rows, 7)["never_fixed_alerts"]
    assert [(n["alert"], n["count"]) for n in never] == [("NoisyAlert", 4)]


def test_stats_with_no_incidents_does_not_divide_by_zero():
    s = incident_stats([], 7)
    assert s["total"] == 0 and s["needed_a_human_pct"] == 0 and s["recurring"] == []
    assert "Incidents over the last 7 days: 0" in render_stats(s)


# ---- handoff -------------------------------------------------------------------------------------
def test_tried_summarises_the_audit_trail_in_order():
    audit = [
        {"event": "triage", "detail": {"playbook": "service_no_endpoints"}},
        {"event": "collect", "detail": {"n": 6}},  # not meaningful to a person
        {"event": "propose", "detail": {"action": "patch_service_selector"}},
        {"event": "escalate", "detail": {"reason": "checks failed"}},
    ]
    assert tried(audit) == [
        "triaged to playbook service_no_endpoints",
        "recommended patch_service_selector",
        "escalated: checks failed",
    ]


def test_handoff_lists_unfinished_incidents_most_urgent_first_with_next_steps():
    open_rows = [
        row(1, "rca_only", age_min=300),
        row(2, "escalated", age_min=100),
        row(4, "running", age_min=2),
    ]
    h = build_handoff(
        open_rows,
        {"inc-0002": [{"event": "escalate", "detail": {"reason": "unsafe"}}]},
        [row(9)],
        24,
        NOW,
    )
    assert [i["status"] for i in h["open"]] == ["escalated", "rca_only", "running"]
    assert "kubeops show inc-0001" in h["open"][1]["next_step"]
    assert h["open"][0]["tried"] == ["escalated: unsafe"]
    assert [r["id"] for r in h["resolved_in_window"]] == ["inc-0009"]
