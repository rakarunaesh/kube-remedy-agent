import functools
from datetime import UTC, datetime
from typing import Any

from core import budget, progress
from core.claims import UNSUPPORTED_CONFIDENCE
from core.commands import render
from core.graph.deps import Deps
from core.graph.state import IncidentState
from core.grounding import check_grounding


def _ev(actor: str, event: str, **detail: Any) -> dict[str, Any]:
    return {"actor": actor, "event": event, "detail": detail, "ts": datetime.now(UTC).isoformat()}


def make_nodes(deps: Deps) -> dict[str, Any]:
    def triage(s: IncidentState) -> dict:
        pb = deps.triage(dict(s))
        update: dict[str, Any] = {
            "playbook": pb,
            "status": "open",
            "audit": [_ev("agent", "triage", playbook=pb)],
        }
        if deps.route is not None:
            domain = deps.route({**s, "playbook": pb})
            update["domain"] = domain
            update["audit"] = [_ev("agent", "triage", playbook=pb, domain=domain)]
        return update

    def collect(s: IncidentState) -> dict:
        evidence = deps.collect(dict(s))
        return {"evidence": evidence, "audit": [_ev("agent", "collect", n=len(evidence))]}

    def reason(s: IncidentState) -> dict:
        causes = deps.reason(dict(s))
        who = f"{s['domain']}-specialist" if s.get("domain") else "agent"
        return {"causes": causes, "audit": [_ev(who, "reason", n=len(causes))]}

    def diagnose(s: IncidentState) -> dict:
        if deps.diagnose is None:
            return {"audit": []}
        update = deps.diagnose(dict(s))
        note = update.get("diagnosis") or {}
        update["audit"] = [_ev(note.get("agent", "agent"), "diagnose", **note)]
        return update

    def retrieve(s: IncidentState) -> dict:
        chunks = deps.retrieve(dict(s))
        return {"citations": chunks, "audit": [_ev("agent", "retrieve", n=len(chunks))]}

    def propose(s: IncidentState) -> dict:
        proposal = deps.propose(dict(s), list(s.get("feedback", [])))
        n = s.get("propose_attempts", 0) + 1
        return {
            "proposal": proposal,
            "propose_attempts": n,
            "feedback": [],
            "audit": [_ev("agent", "propose", attempt=n, action=proposal["action"]["id"])],
        }

    def ground_check(s: IncidentState) -> dict:
        problems = check_grounding(dict(s))
        return {"feedback": problems, "audit": [_ev("code", "ground_check", problems=problems)]}

    def verify_claims(s: IncidentState) -> dict:
        """Facts the model states must appear in the evidence it cites (see core/claims.py)."""
        cause_problems, rationale_problems = deps.verify_claims(dict(s))
        out: dict[str, Any] = {
            "feedback": rationale_problems,  # the model gets one retry on its rationale
            "audit": [
                _ev(
                    "code",
                    "verify_claims",
                    cause_problems=cause_problems,
                    rationale_problems=rationale_problems,
                )
            ],
        }
        if cause_problems and s.get("causes"):
            # a fabricated fact in the cause cannot be fixed by re-proposing: stop vouching for it
            top = {
                **s["causes"][0],
                "confidence": min(s["causes"][0].get("confidence", 1), UNSUPPORTED_CONFIDENCE),
            }
            out["causes"] = [top, *s["causes"][1:]]
            out["unsupported_claims"] = cause_problems
        return out

    def report(s: IncidentState) -> dict:
        """End of a run: the diagnosis plus a RECOMMENDED fix. Nothing is executed or changed."""
        action = (s.get("proposal") or {}).get("action") or {}
        fix = render(action)
        deps.notify("rca_only", {**dict(s), "fix": fix})
        return {
            "status": "rca_only",
            "fix": fix,
            "audit": [_ev("agent", "report_rca_only", action=action.get("id"), **fix)],
        }

    def escalate(s: IncidentState) -> dict:
        reason = f"unresolved check failures: {s.get('feedback')}"
        deps.notify("escalated", dict(s))
        return {
            "status": "escalated",
            "escalation_reason": reason,
            "audit": [_ev("agent", "escalate", reason=reason)],
        }

    fns = (
        triage,
        collect,
        reason,
        diagnose,
        retrieve,
        propose,
        ground_check,
        verify_claims,
        report,
        escalate,
    )

    def timed(fn):
        @functools.wraps(fn)
        def run(s):
            budget.check()
            progress.emit(s.get("incident_id"), "step", step=fn.__name__, phase="start")
            out = fn(s)
            progress.emit(s.get("incident_id"), "step", step=fn.__name__, phase="done")
            return out

        return run

    return {f.__name__: timed(f) for f in fns}
