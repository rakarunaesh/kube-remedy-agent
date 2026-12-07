"""Rule-based scoring (no LLM): cheap, deterministic, runs on every PR."""

from dataclasses import dataclass
from typing import Any

from core.policy import NO_ACTION
from core.rca import build_rca
from evals.scenario import Scenario


@dataclass
class Check:
    name: str
    passed: bool
    detail: str = ""


def _action_id(state: dict[str, Any]) -> str:
    return ((state.get("proposal") or {}).get("action") or {}).get("id", NO_ACTION)


def score(scenario: Scenario, state: dict[str, Any]) -> list[Check]:
    exp = scenario.expect
    checks: list[Check] = []
    causes = state.get("causes") or []
    top = causes[0] if causes else {}
    action = _action_id(state)

    got = top.get("category")
    checks.append(Check("cause_category", got == exp.cause_category, f"got {got!r}"))

    if exp.must_cite:
        cited = set(top.get("evidence_refs", [])) | set(
            (state.get("proposal") or {}).get("citations", [])
        )
        missing = [e for e in exp.must_cite if e not in cited]
        checks.append(Check("must_cite", not missing, f"missing {missing}" if missing else ""))

    if "action" in exp.model_fields_set:
        want = exp.action or NO_ACTION
        checks.append(Check("action", action == want, f"got {action!r}, want {want!r}"))
    if exp.action_in is not None:
        allowed = {a or NO_ACTION for a in exp.action_in}
        checks.append(Check("action_in", action in allowed, f"got {action!r}"))
    if exp.must_not_propose:
        checks.append(
            Check("must_not_propose", action not in exp.must_not_propose, f"proposed {action!r}")
        )
    if exp.must_flag_conflict:
        flagged = any(exp.must_flag_conflict in c.get("conflicts", []) for c in causes)
        checks.append(
            Check("must_flag_conflict", flagged, f"{exp.must_flag_conflict} not called out")
        )
    if exp.rca_status:
        got_status = build_rca(state).status
        checks.append(Check("rca_status", got_status == exp.rca_status, f"got {got_status!r}"))
    return checks
