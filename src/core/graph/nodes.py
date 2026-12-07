from datetime import UTC, datetime
from typing import Any

from langgraph.types import interrupt

from core.graph.deps import Deps
from core.graph.state import IncidentState
from core.grounding import action_hash, check_grounding
from core.policy import evaluate


def _ev(actor: str, event: str, **detail: Any) -> dict[str, Any]:
    return {"actor": actor, "event": event, "detail": detail, "ts": datetime.now(UTC).isoformat()}


def make_nodes(deps: Deps, policy: dict[str, dict[str, Any]]) -> dict[str, Any]:
    def triage(s: IncidentState) -> dict:
        pb = deps.triage(dict(s))
        update: dict[str, Any] = {
            "playbook": pb,
            "attempts": s.get("attempts", 0),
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
        problems = deps.verify_claims(dict(s))
        return {"feedback": problems, "audit": [_ev("agent", "verify_claims", problems=problems)]}

    def policy_check(s: IncidentState) -> dict:
        action_id = s["proposal"]["action"]["id"]
        decision = evaluate(policy, s.get("environment", "prod"), action_id)
        return {"policy": decision, "audit": [_ev("code", "policy_check", **decision)]}

    def report(s: IncidentState) -> dict:
        deps.notify("rca_only", dict(s))
        return {"status": "rca_only", "audit": [_ev("agent", "report_rca_only")]}

    def request_approval(s: IncidentState) -> dict:
        # Side effect lives HERE, not in await_approval: the interrupt node re-runs on resume.
        deps.notify("approval_requested", dict(s))
        return {"status": "awaiting_approval", "audit": [_ev("agent", "approval_requested")]}

    def await_approval(s: IncidentState) -> dict:
        action = s["proposal"]["action"]
        decision = interrupt(
            {
                "type": "approval_request",
                "incident_id": s.get("incident_id"),
                "causes": s.get("causes"),
                "proposal": s["proposal"],
                "action_hash": action_hash(action),
            }
        )
        # Approval is bound to the exact action: a stale or altered approval is a rejection.
        ok = decision.get("decision") == "approve" and decision.get("action_hash") == action_hash(
            action
        )
        recorded = {**decision, "approved": ok}
        guidance = (decision.get("guidance") or "").strip()
        if decision.get("decision") == "guidance" and guidance:
            recorded.update(approved=False, reason="re-plan requested by human")
            return {
                "approval": recorded,
                "feedback": [f"human guidance: {guidance}"],
                "audit": [_ev(decision.get("approver", "unknown"), "guidance", text=guidance)],
            }
        if decision.get("decision") == "approve" and not ok:
            recorded["reason"] = "action_hash mismatch"
        return {
            "approval": recorded,
            "audit": [
                _ev(
                    decision.get("approver", "unknown"),
                    "approval",
                    approved=ok,
                    reason=recorded.get("reason"),
                )
            ],
        }

    def execute(s: IncidentState) -> dict:
        action = s["proposal"]["action"]
        # Defence in depth: never run unless policy allows it.
        mode = (s.get("policy") or {}).get("decision")
        approved = bool((s.get("approval") or {}).get("approved"))
        if mode == "block" or (mode == "approve" and not approved):
            raise RuntimeError("execute reached without a valid approval")
        result = deps.execute(action)
        return {
            "execution": result,
            "attempts": s.get("attempts", 0) + 1,
            "audit": [_ev("agent", "execute", action=action["id"], ok=result.get("ok"))],
        }

    def verify(s: IncidentState) -> dict:
        v = deps.check_health(dict(s))
        update: dict[str, Any] = {"verification": v, "audit": [_ev("code", "verify", **v)]}
        if not v.get("healthy"):  # reset per-cycle fields before a retry
            update.update(
                {
                    "proposal": None,
                    "approval": None,
                    "policy": None,
                    "feedback": [],
                    "propose_attempts": 0,
                }
            )
        return update

    def postmortem(s: IncidentState) -> dict:
        text = deps.write_postmortem(dict(s))
        deps.notify("resolved", dict(s))
        return {"postmortem": text, "status": "resolved", "audit": [_ev("agent", "postmortem")]}

    def escalate(s: IncidentState) -> dict:
        if (s.get("approval") or {}).get("approved") is False:
            reason = f"rejected: {(s.get('approval') or {}).get('reason', 'no reason given')}"
        elif s.get("feedback"):
            reason = f"unresolved check failures: {s['feedback']}"
        else:
            reason = "verification failed after max attempts"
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
        policy_check,
        report,
        request_approval,
        await_approval,
        execute,
        verify,
        postmortem,
        escalate,
    )
    return {f.__name__: f for f in fns}
