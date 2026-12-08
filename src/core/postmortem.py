"""Deterministic postmortem for a resolved incident: built from the run's own record, no LLM call.

Everything here comes from graph state (alert, causes, approval, execution, verification, audit),
so it cannot invent facts. It is a draft for a human to extend, not a finished review.
"""

from __future__ import annotations

import json
from typing import Any


def _line(key: str, value: Any) -> str:
    return f"- **{key}:** {value}"


def build_postmortem(state: dict[str, Any]) -> str:
    labels = state.get("alert", {}).get("labels", {})
    causes = state.get("causes") or []
    top = causes[0] if causes else {}
    action = (state.get("proposal") or {}).get("action") or {}
    approval = state.get("approval") or {}
    verification = state.get("verification") or {}
    execution = state.get("execution") or {}

    target = "/".join(
        x for x in (labels.get("namespace"), labels.get("service") or labels.get("pod")) if x
    )
    out = [
        f"# Postmortem draft: {target or state.get('incident_id')} ({state.get('incident_id')})",
        "",
        "## Summary",
        top.get("cause") or "No ranked cause was recorded.",
        "",
        "## Detection",
        _line("alert", labels.get("alertname", "n/a")),
        _line("playbook", state.get("playbook", "n/a")),
        "",
        "## Root cause",
        _line("category", top.get("category", "unknown")),
        _line("confidence", top.get("confidence", "n/a")),
        _line("evidence", ", ".join(top.get("evidence_refs") or []) or "none"),
    ]
    if action:
        out += [
            "",
            "## Resolution",
            _line("action", f"{action.get('id')} {json.dumps(action.get('params') or {})}"),
            _line("approved by", approval.get("approver", "n/a")),
            _line("executed", "yes" if execution.get("ok") else f"no ({execution})"),
            _line("verified healthy", "yes" if verification.get("healthy") else "no"),
            _line("rollback plan", action.get("rollback") or "n/a"),
        ]
    out += ["", "## Timeline"]
    for e in state.get("audit") or []:
        detail = ", ".join(f"{k}={v}" for k, v in (e.get("detail") or {}).items())
        out.append(
            f"- {str(e.get('ts', ''))[11:19]} {e.get('actor')} {e.get('event')} {detail}".rstrip()
        )
    out += [
        "",
        "## Follow-ups",
        "- [ ] Confirm the fix is in version control, not only applied in the cluster.",
        "- [ ] Add monitoring for this failure if it was found late.",
    ]
    return "\n".join(out)
