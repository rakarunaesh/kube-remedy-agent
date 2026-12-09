"""Incident creation, dedup and resolution (no LLM, no tokens)."""

import hashlib
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from core.config import settings
from core.models import Episode, Incident


def fingerprint_for(labels: dict[str, str], given: str | None) -> str:
    if given:
        return given
    canonical = "|".join(f"{k}={labels[k]}" for k in sorted(labels))
    return hashlib.sha256(canonical.encode()).hexdigest()[:16]


def _next_id(db: Session) -> str:
    n = db.scalar(select(func.count()).select_from(Incident)) or 0
    return f"inc-{n + 1:04d}"


def find_active(db: Session, tenant_id: str, fingerprint: str) -> Incident | None:
    """Latest unresolved, non-failed incident for this fingerprint inside the cooldown window.

    A failed investigation must not block a retry, so failed incidents do not dedupe.
    """
    cutoff = datetime.now(UTC) - timedelta(minutes=settings.dedup_cooldown_minutes)
    stmt = (
        select(Incident)
        .where(
            Incident.tenant_id == tenant_id,
            Incident.fingerprint == fingerprint,
            Incident.status.notin_(("resolved", "failed")),
            Incident.created_at >= cutoff,
        )
        .order_by(Incident.created_at.desc())
        .limit(1)
    )
    return db.scalars(stmt).first()


def open_incident(db: Session, alert: dict, tenant_id: str) -> tuple[Incident, bool]:
    """Return (incident, created). created=False means deduped onto an existing one."""
    labels = alert.get("labels", {})
    fp = fingerprint_for(labels, alert.get("fingerprint"))
    existing = find_active(db, tenant_id, fp)
    if existing:
        return existing, False
    inc = Incident(
        id=_next_id(db),
        tenant_id=tenant_id,
        fingerprint=fp,
        alert=alert,
        cluster=labels.get("cluster"),
        namespace=labels.get("namespace"),
        service=labels.get("service") or labels.get("pod") or labels.get("alertname"),
        severity=labels.get("severity"),
        status="open",
    )
    db.add(inc)
    db.commit()
    return inc, True


def resolve_incident(db: Session, alert: dict, tenant_id: str) -> Incident | None:
    fp = fingerprint_for(alert.get("labels", {}), alert.get("fingerprint"))
    inc = find_active(db, tenant_id, fp)
    if inc:
        inc.status = "resolved"
        inc.resolved_at = datetime.now(UTC)
        db.execute(update(Episode).where(Episode.incident_id == inc.id).values(alert_cleared=True))
        db.commit()
    return inc
