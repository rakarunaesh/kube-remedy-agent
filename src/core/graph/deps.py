"""Everything the graph needs from the outside world, injected as plain callables.

Swap stubs for real MCP/LLM-backed implementations without touching the graph.
"""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

State = dict[str, Any]


@dataclass
class Deps:
    triage: Callable[[State], str | None]  # alert -> playbook name (code)
    collect: Callable[[State], list[dict]]  # MCP evidence, trimmed (code)
    reason: Callable[[State], list[dict]]  # ranked causes (LLM)
    retrieve: Callable[[State], list[dict]]  # RAG chunks
    propose: Callable[[State, list[str]], dict]  # proposal; gets feedback (LLM)
    verify_claims: Callable[[State], list[str]]  # unsupported claims (cheap LLM)
    notify: Callable[[str, State], None]  # event name, state (idempotent!)
    execute: Callable[[dict], dict]  # one allowlisted action
    check_health: Callable[[State], dict]  # {healthy: bool, detail: str}
    write_postmortem: Callable[[State], str]
    # Optional multi-agent hooks (None = the single-workflow behaviour, unchanged)
    route: Callable[[State], str] | None = None  # state with playbook -> domain
    diagnose: Callable[[State], dict] | None = None  # bounded follow-up; returns state updates
