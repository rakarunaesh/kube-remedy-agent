import operator
from typing import Annotated, Any, TypedDict


class IncidentState(TypedDict, total=False):
    """All values are plain JSON types so the checkpointer can persist them.

    Node names must not equal any key below (LangGraph restriction).
    """

    incident_id: str
    tenant_id: str
    alert: dict[str, Any]
    environment: str
    playbook: str | None
    domain: str | None  # specialist chosen by the router (multi-agent mode)
    handoff: dict[str, Any] | None  # typed hand-off from the specialist
    diagnosis: dict[str, Any] | None  # what the bounded diagnostic loop did
    evidence: list[dict[str, Any]]  # {id, source, summary}
    causes: list[dict[str, Any]]  # {cause, category, confidence, evidence_refs, conflicts?}
    citations: list[dict[str, Any]]  # retrieved runbook chunks {id, text}
    proposal: dict[str, Any] | None  # {action:{id,params,risk,rollback}, citations:[ids]}
    feedback: list[str]  # problems from checks, sent back to propose
    propose_attempts: int
    policy: dict[str, str] | None  # {decision, reason}
    approval: dict[str, Any] | None  # {decision, approver, reason, action_hash}
    execution: dict[str, Any] | None
    verification: dict[str, Any] | None
    attempts: int  # execute/verify cycles used
    tokens_used: int
    status: str
    escalation_reason: str | None
    postmortem: str | None
    audit: Annotated[list[dict[str, Any]], operator.add]  # append-only
