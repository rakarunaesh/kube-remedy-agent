"""Pluggable answerers for evals and replay: keyword baseline, or the real LLM."""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from core.graph.deps import Deps
from core.llm import Usage
from evals.baseline import baseline_deps


@dataclass
class Backend:
    make_deps: Callable[[list[dict[str, Any]]], Deps]  # frozen evidence -> deps
    usage: Callable[[str], Usage]  # incident/scenario id -> usage so far


def get_backend(name: str) -> Backend:
    if name == "baseline":
        return Backend(baseline_deps, lambda _id: Usage())
    if name == "llm":
        from core.llm import LLM
        from core.llm_nodes import llm_deps

        llm = LLM.from_settings()
        return Backend(lambda evidence: llm_deps(llm, baseline_deps(evidence)), llm.usage)
    if name == "multi":
        from core.agents import multi_agent_deps
        from core.llm import LLM
        from core.llm_nodes import llm_deps

        llm = LLM.from_settings()
        # Frozen evidence: routing and specialist prompts apply; the follow-up loop has no cluster to ask.
        return Backend(
            lambda evidence: multi_agent_deps(
                llm, llm_deps(llm, baseline_deps(evidence)), lambda _s, _src: []
            ),
            llm.usage,
        )
    raise ValueError(f"unknown backend {name!r}")


BACKEND_NAMES = ("baseline", "llm", "multi")
