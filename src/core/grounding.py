"""Deterministic grounding checks (zero tokens). First line of hallucination defence."""

import hashlib
import json
from typing import Any

from core.policy import KNOWN_ACTIONS, NO_ACTION


def action_hash(action: dict[str, Any]) -> str:
    """Stable hash binding an approval to the exact action and params."""
    return hashlib.sha256(json.dumps(action, sort_keys=True).encode()).hexdigest()[:16]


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

    # Parameters must stay inside the alert's own scope (guards against model drift).
    labels = state.get("alert", {}).get("labels", {})
    ns = labels.get("namespace")
    if action.get("id") != NO_ACTION and ns and action.get("params", {}).get("namespace") != ns:
        problems.append(
            f"action namespace {action.get('params', {}).get('namespace')!r} != alert namespace {ns!r}"
        )
    if action.get("id") == "patch_service_selector":
        problems += _check_selector_patch(action.get("params", {}), state.get("evidence", []))
    return problems


def _check_selector_patch(params: dict[str, Any], evidence: list[dict[str, Any]]) -> list[str]:
    """The new selector must be well-formed and every label must appear in collected evidence."""
    from core.remediation import parse_selector

    out: list[str] = []
    if not params.get("service"):
        out.append("patch_service_selector needs a `service` param")
    try:
        labels = parse_selector(params.get("selector", ""))
    except ValueError:
        return [*out, f"selector {params.get('selector')!r} is not key=value[,key=value]"]
    text = "\n".join(str(e.get("summary", "")) for e in evidence)
    for k, v in labels.items():
        if k not in text or v not in text:
            out.append(f"selector label {k}={v} does not appear in any evidence")
    return out
