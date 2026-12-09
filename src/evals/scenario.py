"""Eval scenario files: an alert plus frozen evidence and what a correct answer looks like."""

from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, Field

SCENARIO_DIR = Path(__file__).parent / "scenarios"


class Expect(BaseModel):
    cause_category: str
    must_cite: list[str] = Field(default_factory=list)  # evidence ids the answer must cite
    action: str | None = None  # exact action expected; None means "no_action" (if key present)
    action_in: list[str | None] | None = None  # alternatively, any of these
    must_not_propose: list[str] = Field(default_factory=list)
    must_flag_conflict: str | None = None  # evidence id that must be called out as unreliable
    rca_status: str | None = None  # expected RCA status: diagnosed | inconclusive | no_fault


class Scenario(BaseModel):
    name: str
    origin: str = "authored"  # authored | adk-case (reference prompt, evidence from its own text) | adk-synthetic
    description: str = ""
    alert: dict[str, Any]
    evidence: list[dict[str, Any]]
    expect: Expect


def load_scenarios(directory: Path = SCENARIO_DIR) -> list[Scenario]:
    return [
        Scenario.model_validate(yaml.safe_load(f.read_text()))
        for f in sorted(directory.glob("*.yaml"))
    ]
