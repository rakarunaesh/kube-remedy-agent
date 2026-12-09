"""LangGraph workflow (diagnosis and a recommended fix; the agent never changes the cluster):

triage -> collect -> reason -> diagnose (multi-agent only) -> retrieve -> propose -> ground_check
       -> verify_claims -> report
Failed checks loop back to propose (capped), then escalate.
"""

from typing import Any

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, START, StateGraph

from core.graph.deps import Deps
from core.graph.nodes import make_nodes
from core.graph.state import IncidentState


def build_graph(
    deps: Deps,
    checkpointer: BaseCheckpointSaver | None = None,
    *,
    max_propose: int = 2,
):
    n = make_nodes(deps)
    g = StateGraph(IncidentState)
    for name, fn in n.items():
        g.add_node(name, fn)

    def after_check(next_node: str):
        def route(s: IncidentState) -> str:
            if not s.get("feedback"):
                return next_node
            return "propose" if s.get("propose_attempts", 0) < max_propose else "escalate"

        return route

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
        "verify_claims", after_check("report"), ["report", "propose", "escalate"]
    )
    for terminal in ("report", "escalate"):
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
        "propose_attempts": 0,
        "feedback": [],
        "tokens_used": 0,
        "audit": [],
    }
