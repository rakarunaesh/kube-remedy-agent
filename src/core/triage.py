"""Deterministic triage: alert labels -> playbook. Code only, zero tokens."""

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

PLAYBOOK_DIR = Path(__file__).parent.parent / "playbooks"
GENERIC = "generic"
MAX_COLLECTORS = 12  # hard cap on evidence calls per investigation


@dataclass(frozen=True)
class Playbook:
    name: str
    description: str
    alertnames: tuple[str, ...]
    collect: tuple[str, ...]
    runbook: str | None = None
    labels: dict[str, str] = field(default_factory=dict)  # extra labels that must match


def load_playbooks(directory: Path = PLAYBOOK_DIR) -> dict[str, Playbook]:
    books: dict[str, Playbook] = {}
    seen: dict[str, str] = {}
    for f in sorted(directory.glob("*.yaml")):
        raw = yaml.safe_load(f.read_text())
        match = raw.get("match") or {}
        pb = Playbook(
            name=raw["name"],
            description=raw.get("description", ""),
            alertnames=tuple(match.get("alertnames", [])),
            collect=tuple(raw["collect"]),
            runbook=raw.get("runbook"),
            labels=dict(match.get("labels", {})),
        )
        if len(pb.collect) > MAX_COLLECTORS:
            raise ValueError(
                f"playbook {pb.name} collects {len(pb.collect)} sources (max {MAX_COLLECTORS})"
            )
        for alertname in pb.alertnames:
            if alertname in seen:
                raise ValueError(
                    f"alert '{alertname}' matched by both {seen[alertname]} and {pb.name}"
                )
            seen[alertname] = pb.name
        books[pb.name] = pb
    if GENERIC not in books:
        raise ValueError("a 'generic' fallback playbook is required")
    return books


def triage(alert: dict[str, Any], playbooks: dict[str, Playbook]) -> str:
    labels = alert.get("labels", {})
    for pb in playbooks.values():
        if labels.get("alertname") in pb.alertnames and all(
            labels.get(k) == v for k, v in pb.labels.items()
        ):
            return pb.name
    return GENERIC
