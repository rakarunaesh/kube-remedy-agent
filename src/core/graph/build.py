"""LangGraph workflow:

triage -> collect -> reason -> diagnose (multi-agent only) -> retrieve -> propose -> ground_check -> verify_claims -> policy_check
   policy: block   -> report (RCA only)
           approve -> request_approval -> await_approval (INTERRUPT)
                      -> execute | propose (human guidance, capped) | escalate
           auto    -> execute
execute -> verify -> postmortem | collect (retry, capped) | escalate
Failed checks loop back to propose (capped), then escalate.
"""

from typing import Any

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, START, StateGraph

from core.graph.deps import Deps
from core.graph.nodes import make_nodes
from core.graph.state import IncidentState
from core.policy import DEFAULT_POLICY


def build_graph(
    deps: Deps,
    checkpointer: BaseCheckpointSaver | None = None,
    *,
    policy: dict[str, dict[str, Any]] | None = None,
    max_attempts: int = 2,
    max_propose: int = 2,
):
    n = make_nodes(deps, policy or DEFAULT_POLICY)
    g = StateGraph(IncidentState)
    for name, fn in n.items():
        g.add_node(name, fn)

    def after_check(next_node: str):
        def route(s: IncidentState) -> str:
            if not s.get("feedback"):
                return next_node
            return "propose" if s.get("propose_attempts", 0) < max_propose else "escalate"

        return route

    def after_policy(s: IncidentState) -> str:
        return {"block": "report", "approve": "request_approval", "auto": "execute"}[
            s["policy"]["decision"]
        ]

    def after_approval(s: IncidentState) -> str:
        if (s.get("approval") or {}).get("approved"):
            return "execute"
        # Human gave guidance instead of approving: re-plan (capped), otherwise escalate.
        if s.get("feedback") and s.get("propose_attempts", 0) < max_propose:
            return "propose"
        return "escalate"

    def after_verify(s: IncidentState) -> str:
        if (s.get("verification") or {}).get("healthy"):
            return "postmortem"
        return "collect" if s.get("attempts", 0) < max_attempts else "escalate"

    g.add_edge(START, "triage")
    g.add_edge("triage", "collect")
    g.add_edge("collect", "reason")
    g.add_edge("reason", "diagnose")
    g.add_edge("diagnose", "retrieve")
    g.add_edge("retrieve", "propose")
    g.add_edge("propose", "ground_check")
    g.add_conditional_edges(
        "ground_check", after_check("verify_claims"), ["verify_claims", "propose", "escalate"]
    )
    g.add_conditional_edges(
        "verify_claims", after_check("policy_check"), ["policy_check", "propose", "escalate"]
    )
    g.add_conditional_edges("policy_check", after_policy, ["report", "request_approval", "execute"])
    g.add_edge("request_approval", "await_approval")
    g.add_conditional_edges("await_approval", after_approval, ["execute", "propose", "escalate"])
    g.add_edge("execute", "verify")
    g.add_conditional_edges("verify", after_verify, ["postmortem", "collect", "escalate"])
    for terminal in ("report", "postmortem", "escalate"):
        g.add_edge(terminal, END)
    return g.compile(checkpointer=checkpointer)


def initial_state(
    incident_id: str, alert: dict[str, Any], tenant_id: str = "default"
) -> IncidentState:
    labels = alert.get("labels", {})
    return {
        "incident_id": incident_id,
        "tenant_id": tenant_id,
        "alert": alert,
        "environment": labels.get("env", "prod"),
        "attempts": 0,
        "propose_attempts": 0,
        "feedback": [],
        "tokens_used": 0,
        "audit": [],
    }
