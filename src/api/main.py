import secrets
from collections.abc import Iterator
from typing import Any

from fastapi import BackgroundTasks, Depends, FastAPI, Header, HTTPException, Query
from fastapi.responses import JSONResponse
from sqlalchemy import select
from sqlalchemy.orm import Session
from starlette.background import BackgroundTask

from api.runtime import get_reader, get_runner, lifespan
from api.schemas import AlertmanagerPayload, ApproveIn, InvestigateIn, RejectIn
from core import incidents as svc
from core.config import settings
from core.db import SessionLocal
from core.models import AuditLog, Incident
from core.rca import build_rca
from core.runner import ConflictError, NotFoundError, Runner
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
            "severity": "info",
            "source": "manual",
        },
        "annotations": {},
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
        "pending_approval": inc.proposal,
        "approval_deadline": inc.approval_deadline,
        "audit": [
            {"seq": a.seq, "ts": a.ts, "actor": a.actor, "event": a.event, "detail": a.detail}
            for a in audit
        ],
    }


@app.get("/incidents/{incident_id}/report", dependencies=[Depends(require_api_key)])
def get_report(
    incident_id: str, db: Session = Depends(get_db), runner: Runner = Depends(get_runner)
) -> dict[str, Any]:
    """What the agent concluded: ranked causes, the evidence they cite, policy verdict, proposal."""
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
        "policy": st.get("policy"),
        "proposal": inc.proposal,
        "approval_deadline": inc.approval_deadline,
        "escalation_reason": st.get("escalation_reason"),
        "tokens_total": inc.tokens_total,
        "cost_usd": inc.cost_usd,
    }


def _claim(runner: Runner, incident_id: str) -> bool:
    try:
        return runner.claim_approval(incident_id)
    except NotFoundError:
        raise HTTPException(status_code=404, detail="incident not found") from None
    except ConflictError as e:
        raise HTTPException(status_code=409, detail=str(e)) from None


@app.post(
    "/incidents/{incident_id}/approve", status_code=202, dependencies=[Depends(require_api_key)]
)
def approve(
    incident_id: str,
    body: ApproveIn,
    background: BackgroundTasks,
    x_approver: str = Header(default="api"),
    runner: Runner = Depends(get_runner),
) -> Any:
    expired = _claim(runner, incident_id)
    if expired:  # a late approval is treated as a rejection; never execute on a stale request
        decision = {"decision": "reject", "approver": "system", "reason": "approval expired"}
        return JSONResponse(
            status_code=410,
            content={"detail": "approval window expired; incident escalated"},
            background=BackgroundTask(runner.run_resume, incident_id, decision),
        )
    decision = {"decision": "approve", "approver": x_approver, "action_hash": body.action_hash}
    background.add_task(runner.run_resume, incident_id, decision)
    return {"incident": incident_id, "status": "running"}


@app.post(
    "/incidents/{incident_id}/reject", status_code=202, dependencies=[Depends(require_api_key)]
)
def reject(
    incident_id: str,
    body: RejectIn,
    background: BackgroundTasks,
    x_approver: str = Header(default="api"),
    runner: Runner = Depends(get_runner),
) -> dict[str, str]:
    _claim(runner, incident_id)
    if body.guidance:
        decision = {"decision": "guidance", "approver": x_approver, "guidance": body.guidance}
    else:
        decision = {"decision": "reject", "approver": x_approver, "reason": body.reason}
    background.add_task(runner.run_resume, incident_id, decision)
    return {"incident": incident_id, "status": "running"}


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
