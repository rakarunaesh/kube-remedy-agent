import secrets
from collections.abc import Iterator
from typing import Any

from fastapi import BackgroundTasks, Depends, FastAPI, Header, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from api.runtime import get_reader, get_runner, lifespan
from api.schemas import AlertmanagerPayload, InvestigateIn
from core import incidents as svc
from core import progress
from core.config import settings
from core.db import SessionLocal
from core.models import AuditLog, Incident
from core.rca import build_rca
from core.report import summary as report_summary
from core.runner import Runner
from core.sre.changes import recent_changes
from core.sre.common import ScanError
from core.sre.handoff import load_handoff
from core.sre.stats import incident_stats, load_rows, window_start
from core.sre.sweep import scan

app = FastAPI(title="KubeOps Agent", version="0.1.0", lifespan=lifespan)


def get_db() -> Iterator[Session]:
    with SessionLocal() as db:
        yield db


def require_api_key(
    x_api_key: str = Header(default=""),
    authorization: str = Header(default=""),
) -> None:
    configured = settings.api_key
    # Alertmanager (via the Prometheus Operator) cannot set custom headers, only `Authorization`,
    # so accept `Authorization: Bearer <key>` as well as `X-API-Key: <key>`.
    presented = x_api_key
    if not presented and authorization[:7].lower() == "bearer ":
        presented = authorization[7:].strip()
    # Fail closed: an empty configured key or an empty header never authenticates (compare_digest("", "")
    # is True, so API_KEY="" plus a request with no header would otherwise be let through).
    # Compare bytes: compare_digest raises TypeError on non-ASCII str, which would be a 500, not a 401.
    if (
        not configured
        or not presented
        or not secrets.compare_digest(presented.encode(), configured.encode())
    ):
        raise HTTPException(status_code=401, detail="invalid api key")


@app.get("/health")
def healthz() -> dict[str, str]:
    return {"status": "ok"}


@app.post("/webhooks/alertmanager", dependencies=[Depends(require_api_key)])
def alertmanager_webhook(
    payload: AlertmanagerPayload,
    background: BackgroundTasks,
    db: Session = Depends(get_db),
    runner: Runner = Depends(get_runner),
) -> dict:
    results = []
    for alert in payload.alerts:
        raw = payload.raw(alert)
        if alert.status == "resolved":
            inc = svc.resolve_incident(db, raw, settings.tenant_id)
            results.append({"incident": inc.id if inc else None, "action": "resolved"})
            continue
        inc, created = svc.open_incident(db, raw, settings.tenant_id)
        results.append({"incident": inc.id, "action": "created" if created else "deduped"})
        if created:  # Alertmanager must get its 200 fast, so the run happens after the response
            background.add_task(runner.start, inc.id)
    return {"results": results}


@app.post("/incidents/investigate", status_code=202, dependencies=[Depends(require_api_key)])
def investigate(
    body: InvestigateIn,
    background: BackgroundTasks,
    db: Session = Depends(get_db),
    runner: Runner = Depends(get_runner),
) -> dict:
    """Start the same workflow as an alert would, for a pod a person names (no alert needed)."""
    alert = {
        "status": "firing",
        "labels": {
            "alertname": body.alertname,
            "namespace": body.namespace,
            **({"pod": body.pod} if body.pod else {}),
            **({"service": body.service} if body.service else {}),
            **({"deployment": body.deployment} if body.deployment else {}),
            "severity": "info",
            "source": "manual",
        },
        "annotations": {},
        **({"pasted_logs": body.logs} if body.logs else {}),
    }
    inc, created = svc.open_incident(db, alert, settings.tenant_id)
    if created:
        background.add_task(runner.start, inc.id)
    return {"incident": inc.id, "action": "created" if created else "deduped"}


@app.get("/incidents", dependencies=[Depends(require_api_key)])
def list_incidents(
    status: str | None = None, service: str | None = None, db: Session = Depends(get_db)
) -> list[dict]:
    stmt = select(Incident).order_by(Incident.created_at.desc()).limit(100)
    if status:
        stmt = stmt.where(Incident.status == status)
    if service:
        stmt = stmt.where(Incident.service == service)
    return [
        {
            "id": i.id,
            "status": i.status,
            "service": i.service,
            "namespace": i.namespace,
            "severity": i.severity,
            "created_at": i.created_at,
        }
        for i in db.scalars(stmt)
    ]


@app.get("/incidents/{incident_id}", dependencies=[Depends(require_api_key)])
def get_incident(incident_id: str, db: Session = Depends(get_db)) -> dict[str, Any]:
    inc = db.get(Incident, incident_id)
    if inc is None:
        raise HTTPException(status_code=404, detail="incident not found")
    audit = db.scalars(
        select(AuditLog).where(AuditLog.incident_id == incident_id).order_by(AuditLog.seq)
    )
    return {
        "id": inc.id,
        "status": inc.status,
        "service": inc.service,
        "namespace": inc.namespace,
        "playbook": inc.playbook,
        "created_at": inc.created_at,
        "resolved_at": inc.resolved_at,
        "tokens_total": inc.tokens_total,
        "cost_usd": inc.cost_usd,
        "audit": [
            {"seq": a.seq, "ts": a.ts, "actor": a.actor, "event": a.event, "detail": a.detail}
            for a in audit
        ],
    }


@app.get("/incidents/{incident_id}/progress", dependencies=[Depends(require_api_key)])
def get_progress(incident_id: str, after: int = 0) -> dict[str, Any]:
    """Steps and read-tool calls so far (in memory; lost if the agent restarts)."""
    return {"events": progress.since(incident_id, max(after, 0))}


@app.get("/incidents/{incident_id}/report", dependencies=[Depends(require_api_key)])
def get_report(
    incident_id: str, db: Session = Depends(get_db), runner: Runner = Depends(get_runner)
) -> dict[str, Any]:
    """What the agent concluded: ranked causes, the evidence they cite, and a RECOMMENDED fix (never run)."""
    inc = db.get(Incident, incident_id)
    if inc is None:
        raise HTTPException(status_code=404, detail="incident not found")
    st = runner.state(incident_id)
    return {
        "id": inc.id,
        "status": inc.status,
        "playbook": inc.playbook,
        "causes": st.get("causes") or [],
        "evidence": [
            {"id": e.get("id"), "source": e.get("source"), "summary": e.get("summary")}
            for e in st.get("evidence") or []
        ],
        "rca": build_rca(st).model_dump(),
        "summary": report_summary(st),
        "recommendation": (st.get("proposal") or {}).get("action"),
        "rationale": (st.get("proposal") or {}).get("rationale"),
        "fix": st.get("fix") or {"commands": [], "verify": []},
        "escalation_reason": st.get("escalation_reason"),
        "tokens_total": inc.tokens_total,
        "cost_usd": inc.cost_usd,
    }


# ---- read-only SRE reports ---------------------------------------------------------------------------
NAMESPACE = Query(pattern=r"^[a-z0-9]([-a-z0-9]{0,61}[a-z0-9])?$")
SCAN_STATUS = {"forbidden": 403, "invalid": 422}


def _scan_error(e: ScanError) -> HTTPException:
    return HTTPException(status_code=SCAN_STATUS.get(e.kind, 502), detail=str(e))


@app.get("/ops/scan", dependencies=[Depends(require_api_key)])
def ops_scan(namespace: str = NAMESPACE, reader: Any = Depends(get_reader)) -> dict[str, Any]:
    """Health sweep of one namespace: unhealthy pods, warnings, quotas, nodes, risks. Read-only."""
    try:
        return scan(reader, namespace)
    except ScanError as e:
        raise _scan_error(e) from e


@app.get("/ops/changes", dependencies=[Depends(require_api_key)])
def ops_changes(
    namespace: str = NAMESPACE,
    hours: int = Query(24, ge=1, le=168),
    reader: Any = Depends(get_reader),
) -> dict[str, Any]:
    """What changed recently in a namespace: rollouts, new workloads, scaling, warnings."""
    try:
        return recent_changes(reader, namespace, hours)
    except ScanError as e:
        raise _scan_error(e) from e


@app.get("/ops/stats", dependencies=[Depends(require_api_key)])
def ops_stats(days: int = Query(7, ge=1, le=90), db: Session = Depends(get_db)) -> dict[str, Any]:
    """Incident counts, time to resolve, recurring and never-fixed alerts over the last N days."""
    rows = load_rows(db, window_start(days), settings.tenant_id)
    return incident_stats(rows, days)


@app.get("/ops/handoff", dependencies=[Depends(require_api_key)])
def ops_handoff(
    hours: int = Query(24, ge=1, le=168), db: Session = Depends(get_db)
) -> dict[str, Any]:
    """On-call handoff: unfinished incidents, what was tried, what is waiting, the next step."""
    return load_handoff(db, hours, settings.tenant_id)
