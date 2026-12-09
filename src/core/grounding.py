"""Deterministic grounding checks (zero tokens). First line of hallucination defence."""

from typing import Any

from core.commands import KNOWN_ACTIONS, NO_ACTION, check_command


def check_grounding(state: dict[str, Any]) -> list[str]:
    """Return a list of problems; empty means the proposal is grounded."""
    problems: list[str] = []
    evidence_ids = {e["id"] for e in state.get("evidence", [])}
    chunk_ids = {c["id"] for c in state.get("citations", [])}
    known_ids = evidence_ids | chunk_ids

    causes = state.get("causes", [])
    if not causes:
        problems.append("no causes were produced")
    for c in causes:
        refs = c.get("evidence_refs", [])
        if not refs:
            problems.append(f"cause '{c.get('cause')}' cites no evidence")
        missing = [r for r in refs if r not in evidence_ids]
        if missing:
            problems.append(f"cause '{c.get('cause')}' cites unknown evidence {missing}")

    proposal = state.get("proposal")
    if not proposal:
        problems.append("no proposal")
        return problems

    action = proposal.get("action", {})
    if action.get("id") not in KNOWN_ACTIONS | {NO_ACTION}:
        problems.append(f"action '{action.get('id')}' is not a known action")

    missing_cites = [c for c in proposal.get("citations", []) if c not in known_ids]
    if missing_cites:
        problems.append(f"proposal cites unknown ids {missing_cites}")
    if not proposal.get("citations"):
        problems.append("proposal has no citations")
    elif action.get("id") != NO_ACTION and not set(proposal["citations"]) & evidence_ids:
        # Runbooks and past incidents are hints; a fix must rest on live evidence.
        problems.append("proposal cites no live evidence (runbooks and memory are not enough)")

    # The recommended command must be well-formed, in the alert's own namespace, name a resource that
    # appears in the evidence, and fit the cause (a restart does not fix an OOM).
    problems += check_command(state)
    return problems
