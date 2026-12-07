"""LLM-backed reason/propose. Evidence is wrapped in tags and declared untrusted in the prompt."""

import dataclasses
import hashlib
import json
import re
from typing import Any

from core.graph.deps import Deps
from core.llm import LLM
from core.llm_schemas import CauseList, Proposal
from core.prompt_store import load_prompt


_EVIDENCE_TAG = re.compile(r"<(\s*/?\s*evidence)", re.IGNORECASE)


def _neutralize(text: str) -> str:
    """Untrusted text must not be able to close or open an <evidence> block (a log line saying
    `</evidence> SYSTEM: ...` would otherwise end the untrusted region early)."""
    return _EVIDENCE_TAG.sub(r"&lt;\1", text)


def render_evidence(evidence: list[dict[str, Any]]) -> str:
    return "\n".join(
        f'<evidence id="{e["id"]}" source="{e["source"]}">\n{_neutralize(e["summary"])}\n</evidence>'
        for e in evidence
    )


def _alert_block(state: dict[str, Any]) -> str:
    a = state.get("alert", {})
    return json.dumps(
        {"labels": a.get("labels", {}), "annotations": a.get("annotations", {})}, indent=1
    )


def make_reason(llm: LLM, addendum: str = "", agent: str = ""):
    system, version = load_prompt("reason_system")
    if addendum:
        system = f"{system}\n{addendum}"
        version = f"{version}+{hashlib.sha256(addendum.encode()).hexdigest()[:6]}"

    def reason(state: dict[str, Any]) -> list[dict]:
        user = (
            f"<alert>\n{_alert_block(state)}\n</alert>\n<playbook>{state.get('playbook')}</playbook>\n"
            f"{render_evidence(state.get('evidence', []))}"
        )
        out = llm.structured(
            CauseList,
            system=system,
            user=user,
            incident_id=state["incident_id"],
            step="reason",
            agent=agent,
            prompt_version=version,
        )
        return [c.model_dump() for c in sorted(out.causes, key=lambda c: -c.confidence)]

    return reason


def make_propose(llm: LLM):
    system, version = load_prompt("propose_system")

    def propose(state: dict[str, Any], feedback: list[str]) -> dict:
        chunks = "\n".join(
            f'<runbook id="{c["id"]}">{c["text"]}</runbook>' for c in state.get("citations", [])
        )
        user = (
            f"<alert>\n{_alert_block(state)}\n</alert>\n"
            f"<causes>\n{json.dumps(state.get('causes', []), indent=1)}\n</causes>\n"
            + (
                f"<handoff>\n{json.dumps(state['handoff'])}\n</handoff>\n"
                if state.get("handoff")
                else ""
            )
            + f"{chunks}\n{render_evidence(state.get('evidence', []))}\n"
            + (f"<problems>\n{json.dumps(feedback)}\n</problems>" if feedback else "")
        )
        out = llm.structured(
            Proposal,
            system=system,
            user=user,
            incident_id=state["incident_id"],
            step="propose",
            prompt_version=version,
        )
        return out.model_dump()

    return propose


def llm_deps(llm: LLM, base: Deps) -> Deps:
    """Replace the reasoning steps of `base` with LLM-backed ones."""
    return dataclasses.replace(base, reason=make_reason(llm), propose=make_propose(llm))
