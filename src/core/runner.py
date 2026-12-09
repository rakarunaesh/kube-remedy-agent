"""Runs the incident graph and keeps the incidents/audit_log tables in step with it.

The graph (checkpointed in Postgres) is the source of truth for a run; the incidents row is a
queryable projection of it. thread_id == incident_id, so any process can resume any run.
"""

import logging
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from core import budget
from core.budget import InvestigationTimeout
from core.graph.build import initial_state
from core.llm import BudgetExceeded, Usage
from core.models import AuditLog, Incident

log = logging.getLogger("copilot.runner")


class NotFoundError(Exception):
    pass


class Runner:
    def __init__(
        self,
        graph: Any,
        session_factory: Callable[[], Session],
        usage: Callable[[str], Usage] | None = None,
        memory: Any = None,
        time_limit_seconds: float = 0,
    ) -> None:
        self.time_limit = time_limit_seconds
        self.graph = graph
        self.session_factory = session_factory
        self.usage = usage  # per-incident LLM usage, if an LLM is in use
        self.memory = memory  # MemoryStore: past investigations, recorded when an RCA completes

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

    # ---- reads -------------------------------------------------------------------------------
    def state(self, incident_id: str) -> dict[str, Any]:
        """Current graph state of a run ({} if it has not produced any yet)."""
        return dict(self.graph.get_state(self._cfg(incident_id)).values or {})

    # ---- internals ---------------------------------------------------------------------------
    def _run(self, incident_id: str, payload: Any) -> None:
        token = budget.start(self.time_limit)
        try:
            out = self.graph.invoke(payload, self._cfg(incident_id))
        except InvestigationTimeout:
            log.warning("%s ran out of time (%ss); marking it failed", incident_id, self.time_limit)
            with self.session_factory() as db:
                inc = db.get(Incident, incident_id)
                if inc:
                    inc.status = "failed"
                    self._record_usage(inc)
                    seq = db.scalar(
                        select(func.count())
                        .select_from(AuditLog)
                        .where(AuditLog.incident_id == incident_id)
                    )
                    db.add(
                        AuditLog(
                            incident_id=incident_id,
                            seq=seq or 0,
                            actor="code",
                            event="budget_exceeded",
                            detail={"seconds": self.time_limit},
                            ts=datetime.now(UTC),
                        )
                    )
                    db.commit()
            return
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
        finally:
            budget.stop(token)
        self._sync(incident_id, out)

    def _sync(self, incident_id: str, out: dict[str, Any]) -> None:
        with self.session_factory() as db:
            inc = db.get(Incident, incident_id)
            if inc is None:
                return
            inc.playbook = out.get("playbook") or inc.playbook
            inc.status = out.get("status") or inc.status
            if inc.status == "rca_only" and self.memory is not None:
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
