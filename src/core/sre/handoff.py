"""On-call handoff: what is open, what was tried, what is waiting, and what to do next.

Built from the incidents table and the audit trail. No cluster access and no model call.
"""

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from core.models import AuditLog, Incident
from core.sre.stats import _row

# Most urgent first.
ORDER = ["escalated", "failed", "rca_only", "running", "open"]
NEXT_STEP = {
    "escalated": "a person must take over: the agent could not resolve it",
    "failed": "the agent run failed before finishing: check the agent logs, then re-investigate",
    "rca_only": "diagnosed: review `kubeops show {id}` and run the recommended command by hand",
    "running": "investigation in progress: no action needed yet",
    "open": "queued: no action needed yet",
}


def tried(audit: list[dict[str, Any]]) -> list[str]:
    """One line per meaningful step the agent or code took, in order."""
    out: list[str] = []
    for a in audit:
        e, d = a["event"], a.get("detail") or {}
        if e == "triage":
            out.append(f"triaged to playbook {d.get('playbook')}")
        elif e == "propose":
            out.append(f"recommended {d.get('action')}")
        elif e == "escalate":
            out.append(f"escalated: {d.get('reason')}")
    return out


def build_handoff(
    open_rows: list[dict[str, Any]],
    audits: dict[str, list[dict[str, Any]]],
    resolved_rows: list[dict[str, Any]],
    hours: int,
    now: datetime | None = None,
) -> dict[str, Any]:
    now = now or datetime.now(UTC)
    items = []
    for r in open_rows:
        items.append(
            {
                "id": r["id"],
                "status": r["status"],
                "alert": r["alertname"],
                "where": f"{r['namespace']}/{r['service']}",
                "age_minutes": round((now - r["created_at"]).total_seconds() / 60),
                "tried": tried(audits.get(r["id"], [])),
                "next_step": NEXT_STEP.get(r["status"], "check status").format(id=r["id"]),
            }
        )
    items.sort(
        key=lambda i: (ORDER.index(i["status"]) if i["status"] in ORDER else 99, -i["age_minutes"])
    )
    return {
        "window_hours": hours,
        "open": items,
        "resolved_in_window": [
            {"id": r["id"], "alert": r["alertname"], "where": f"{r['namespace']}/{r['service']}"}
            for r in resolved_rows
        ],
    }


def load_handoff(
    db: Session, hours: int, tenant: str | None = None, now: datetime | None = None
) -> dict[str, Any]:
    from datetime import timedelta

    now = now or datetime.now(UTC)
    base = select(Incident).order_by(Incident.created_at.desc())
    if tenant:
        base = base.where(Incident.tenant_id == tenant)
    # Unfinished incidents matter however old they are; resolved ones only inside the window.
    open_rows = [_row(i) for i in db.scalars(base.where(Incident.status != "resolved").limit(50))]
    since = now - timedelta(hours=hours)
    resolved = [
        _row(i)
        for i in db.scalars(
            base.where(Incident.status == "resolved", Incident.created_at >= since).limit(50)
        )
    ]
    audits: dict[str, list[dict[str, Any]]] = {}
    ids = [r["id"] for r in open_rows]
    if ids:
        for a in db.scalars(
            select(AuditLog).where(AuditLog.incident_id.in_(ids)).order_by(AuditLog.seq)
        ):
            audits.setdefault(a.incident_id, []).append({"event": a.event, "detail": a.detail})
    return build_handoff(open_rows, audits, resolved, hours, now)
