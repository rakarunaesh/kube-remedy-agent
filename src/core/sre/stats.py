"""Incident statistics for toil and alert-noise review: counts, time to resolve, recurrence.

Pure functions over incident rows (plain dicts), plus a thin loader. No cluster access.
"""

import statistics
from collections import Counter
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from core.models import Incident

NEEDS_HUMAN = {"escalated", "rca_only", "failed"}


def _by_count(row: dict[str, Any]) -> int:
    return -int(row["count"])


def _row(i: Incident) -> dict[str, Any]:
    labels = (i.alert or {}).get("labels", {})
    return {
        "id": i.id,
        "status": i.status,
        "alertname": labels.get("alertname"),
        "namespace": i.namespace,
        "service": i.service or labels.get("pod"),
        "playbook": i.playbook,
        "severity": i.severity,
        "created_at": i.created_at,
        "resolved_at": i.resolved_at,
        "cost_usd": i.cost_usd,
        "tokens": i.tokens_total,
        "proposal": i.proposal,
        "approval_deadline": i.approval_deadline,
    }


def load_rows(db: Session, since: datetime, tenant: str | None = None) -> list[dict[str, Any]]:
    stmt = select(Incident).where(Incident.created_at >= since).order_by(Incident.created_at)
    if tenant:
        stmt = stmt.where(Incident.tenant_id == tenant)
    return [_row(i) for i in db.scalars(stmt)]


def _minutes(a: datetime, b: datetime) -> float:
    return (b - a).total_seconds() / 60


def _pct(values: list[float], q: float) -> float | None:
    if not values:
        return None
    s = sorted(values)
    return round(s[min(len(s) - 1, int(q * len(s)))], 1)


def incident_stats(rows: list[dict[str, Any]], days: int = 7) -> dict[str, Any]:
    total = len(rows)
    by_status = Counter(r["status"] for r in rows)
    ttr = [
        _minutes(r["created_at"], r["resolved_at"])
        for r in rows
        if r["status"] == "resolved" and r.get("resolved_at") and r.get("created_at")
    ]
    groups: dict[tuple, list[dict[str, Any]]] = {}
    for r in rows:
        groups.setdefault((r["alertname"], r["namespace"], r["service"]), []).append(r)
    recurring = sorted(
        (
            {
                "alert": k[0],
                "where": f"{k[1]}/{k[2]}",
                "count": len(v),
                "last_seen": max(x["created_at"] for x in v).isoformat(),
                "statuses": dict(Counter(x["status"] for x in v)),
            }
            for k, v in groups.items()
            if len(v) >= 2
        ),
        key=_by_count,
    )[:5]
    by_alert: dict[str | None, list[dict[str, Any]]] = {}
    for r in rows:
        by_alert.setdefault(r["alertname"], []).append(r)
    # Alerts that keep firing and never end in a verified fix are candidates to tune, route or delete.
    never_fixed = sorted(
        (
            {"alert": a, "count": len(v), "statuses": dict(Counter(x["status"] for x in v))}
            for a, v in by_alert.items()
            if len(v) >= 3 and not any(x["status"] == "resolved" for x in v)
        ),
        key=_by_count,
    )
    human = sum(by_status[s] for s in NEEDS_HUMAN)
    return {
        "days": days,
        "total": total,
        "by_status": dict(by_status),
        "by_alert": dict(Counter(r["alertname"] for r in rows).most_common(8)),
        "by_playbook": dict(Counter(r["playbook"] for r in rows).most_common(8)),
        "resolved": by_status["resolved"],
        "needed_a_human": human,
        "needed_a_human_pct": round(100 * human / total) if total else 0,
        "time_to_resolve_minutes": {
            "n": len(ttr),
            "median": round(statistics.median(ttr), 1) if ttr else None,
            "p90": _pct(ttr, 0.9),
        },
        "recurring": recurring,
        "never_fixed_alerts": never_fixed,
        "cost_usd": round(sum(r.get("cost_usd") or 0 for r in rows), 4),
    }


def window_start(days: int, now: datetime | None = None) -> datetime:
    return (now or datetime.now(UTC)) - timedelta(days=days)
