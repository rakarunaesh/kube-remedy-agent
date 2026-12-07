"""Runs the incident graph and keeps the incidents/audit_log tables in step with it.

The graph (checkpointed in Postgres) is the source of truth for a run; the incidents row is a
queryable projection of it. thread_id == incident_id, so any process can resume any run.
"""

import logging
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

from langgraph.types import Command
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from core.graph.build import initial_state
from core.llm import BudgetExceeded, Usage
from core.models import AuditLog, Incident

log = logging.getLogger("copilot.runner")


class NotFoundError(Exception):
    pass


class ConflictError(Exception):
    """The incident is not waiting for approval (already handled, resolved, or still running)."""


class Runner:
    def __init__(
        self,
        graph: Any,
        session_factory: Callable[[], Session],
        approval_ttl_minutes: int = 30,
        usage: Callable[[str], Usage] | None = None,
        memory: Any = None,
    ) -> None:
        self.graph = graph
        self.session_factory = session_factory
        self.approval_ttl = timedelta(minutes=approval_ttl_minutes)
        self.usage = usage  # per-incident LLM usage, if an LLM is in use
        self.memory = memory  # MemoryStore: verified episodes are recorded on resolution

    @staticmethod
    def _cfg(incident_id: str) -> dict[str, Any]:
        return {"configurable": {"thread_id": incident_id}}

    # ---- start a run -------------------------------------------------------------------------
    def start(self, incident_id: str) -> None:
        with self.session_factory() as db:
            inc = db.get(Incident, incident_id)
            if inc is None:
                return
            alert, tenant = inc.alert, inc.tenant_id
            inc.status = "running"
            db.commit()
        self._run(incident_id, initial_state(incident_id, alert, tenant))

    # ---- human decisions ---------------------------------------------------------------------
    def claim_approval(self, incident_id: str) -> bool:
        """Atomically move awaiting_approval -> running so only one decision can win.

        Returns True if the approval window had already expired.
        Raises NotFoundError / ConflictError.
        """
        with self.session_factory() as db:
            inc = db.get(Incident, incident_id)
            if inc is None:
                raise NotFoundError(incident_id)
            deadline = inc.approval_deadline
            claimed = db.execute(
                update(Incident)
                .where(Incident.id == incident_id, Incident.status == "awaiting_approval")
                .values(status="running")
            ).rowcount
            db.commit()
            if not claimed:
                raise ConflictError(f"{incident_id} is not awaiting approval (status={inc.status})")
        return deadline is not None and datetime.now(UTC) > deadline

    def run_resume(self, incident_id: str, decision: dict[str, Any]) -> None:
        self._run(incident_id, Command(resume=decision))

    # ---- reads -------------------------------------------------------------------------------
    def pending(self, incident_id: str) -> dict[str, Any] | None:
        snap = self.graph.get_state(self._cfg(incident_id))
        for task in snap.tasks:
            for intr in task.interrupts:
                return intr.value
        return None

    def state(self, incident_id: str) -> dict[str, Any]:
        """Current graph state of a run ({} if it has not produced any yet)."""
        return dict(self.graph.get_state(self._cfg(incident_id)).values or {})

    # ---- internals ---------------------------------------------------------------------------
    def _run(self, incident_id: str, payload: Any) -> None:
        try:
            out = self.graph.invoke(payload, self._cfg(incident_id))
        except BudgetExceeded:
            log.warning("%s hit its LLM token budget; escalating to a human", incident_id)
            with self.session_factory() as db:
                inc = db.get(Incident, incident_id)
                if inc:
                    inc.status = "escalated"
                    self._record_usage(inc)
                    db.commit()
            return
        except Exception:
            log.exception("graph run failed for %s", incident_id)
            with self.session_factory() as db:
                inc = db.get(Incident, incident_id)
                if inc:
                    inc.status = "failed"
                    db.commit()
            return
        self._sync(incident_id, out)

    def _sync(self, incident_id: str, out: dict[str, Any]) -> None:
        interrupts = out.get("__interrupt__") or []
        with self.session_factory() as db:
            inc = db.get(Incident, incident_id)
            if inc is None:
                return
            inc.playbook = out.get("playbook") or inc.playbook
            if interrupts:
                inc.status = "awaiting_approval"
                inc.proposal = interrupts[0].value
                inc.approval_deadline = datetime.now(UTC) + self.approval_ttl
            else:
                inc.status = out.get("status") or inc.status
                inc.proposal = None
                inc.approval_deadline = None
                if inc.status == "resolved":
                    inc.resolved_at = datetime.now(UTC)
                    if self.memory is not None:
                        self.memory.record(out)
            self._record_usage(inc)
            self._persist_audit(db, incident_id, out.get("audit", []))
            db.commit()

    def _record_usage(self, inc: Incident) -> None:
        if self.usage is not None:
            u = self.usage(inc.id)
            inc.tokens_total, inc.cost_usd = u.total_tokens, u.cost_usd

    @staticmethod
    def _persist_audit(db: Session, incident_id: str, events: list[dict[str, Any]]) -> None:
        done = (
            db.scalar(
                select(func.count())
                .select_from(AuditLog)
                .where(AuditLog.incident_id == incident_id)
            )
            or 0
        )
        for seq, e in enumerate(events):
            if seq >= done:
                db.add(
                    AuditLog(
                        incident_id=incident_id,
                        seq=seq,
                        actor=e["actor"],
                        event=e["event"],
                        detail=e.get("detail", {}),
                        ts=datetime.fromisoformat(e["ts"]),
                    )
                )
