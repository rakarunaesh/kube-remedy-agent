"""Specialist agents inside the one fixed graph: route -> specialist reason -> bounded diagnosis.

Not free-form agent chat. Code routes by playbook (the model only breaks ties for the generic
playbook); each specialist is the same reasoning step with a domain prompt; a diagnostic loop may
ask for at most two extra evidence sources from a per-domain allowlist, once, when the first answer
is weak. Hand-offs are typed. Any failure keeps the evidence and causes already gathered.
"""

import dataclasses
import logging
from collections.abc import Callable
from typing import Any, Literal

from pydantic import BaseModel, Field

from core.graph.deps import Deps
from core.llm import LLM, BudgetExceeded
from core.llm_nodes import make_reason, render_evidence
from core.prompt_store import load_prompt

log = logging.getLogger("kubeops.agents")
Domain = Literal["workload", "network", "cluster"]
DOMAINS: tuple[str, ...] = ("workload", "network", "cluster")
DEFAULT_DOMAIN = "workload"

PLAYBOOK_DOMAIN: dict[str, str] = {
    "crashloop": "workload",
    "oom": "workload",
    "image_pull": "workload",
    "config_error": "workload",
    "probe_failure": "workload",
    "job_failed": "workload",
    "cpu_throttling": "workload",
    "rollout_stuck": "cluster",
    "cronjob_not_running": "cluster",
    "statefulset_stuck": "cluster",
    "daemonset_incomplete": "cluster",
    "pdb_blocking": "cluster",
    "node_not_ready": "cluster",
    "evicted": "cluster",
    "ingress_errors": "network",
    "admission_denied": "cluster",
    "service_no_endpoints": "network",
    "unschedulable": "cluster",
    "quota_exceeded": "cluster",
    "no_replicas": "cluster",
    "pvc_pending": "cluster",
    "hpa_trouble": "cluster",
}
# Evidence sources a domain's diagnostic loop may add (all are read-only collectors).
EXTRA_SOURCES: dict[str, tuple[str, ...]] = {
    "workload": (
        "previous_logs",
        "log_signals",
        "describe",
        "events",
        "top",
        "namespace_events",
        "owner",
    ),
    "network": (
        "service",
        "endpoints",
        "pods",
        "networkpolicies",
        "namespace_events",
        "ingress",
    ),
    "cluster": (
        "namespace_events",
        "quota",
        "pdbs",
        "replicasets",
        "pvc",
        "hpa",
        "deployment",
        "nodes",
        "node",
        "statefulset",
        "daemonset",
        "cronjob",
        "workloads",
        "webhooks",
        "volumeattachments",
    ),
}
MAX_EXTRA_SOURCES = 2
WEAK_CONFIDENCE = 0.6
DIAGNOSE_BUDGET_SHARE = 0.5  # the loop may not start once half the incident budget is spent


class RouteChoice(BaseModel):
    domain: Domain


class NextSources(BaseModel):
    sources: list[str] = Field(description="Collector names to add (at most two are used)")


class Handoff(BaseModel):
    """What the specialist passes on: ids and short facts, never raw tool output."""

    domain: str
    evidence_ids: list[str]
    confirmed_facts: list[str]  # top cause when confident and cited at least twice
    hypotheses: list[str]  # everything else


def route_domain(state: dict[str, Any], llm: LLM | None = None) -> str:
    pb = state.get("playbook")
    if pb in PLAYBOOK_DOMAIN:
        return PLAYBOOK_DOMAIN[pb]
    labels = state.get("alert", {}).get("labels", {})
    if llm is not None and pb == "generic":  # ambiguous only: one cheap call
        try:
            out = llm.structured(
                RouteChoice,
                system="Classify a Kubernetes alert into one domain: workload (pods/containers), "
                "network (services/endpoints/policies), cluster (nodes/scheduling/storage/quota/admission).",
                user=str(
                    {"labels": labels, "annotations": state.get("alert", {}).get("annotations")}
                ),
                incident_id=state["incident_id"],
                step="route",
                tier="cheap",
            )
            return out.domain
        except BudgetExceeded:
            raise
        except Exception:
            log.warning("router LLM failed; using label heuristics", exc_info=True)
    if labels.get("service") and not labels.get("pod"):
        return "network"
    return DEFAULT_DOMAIN


def make_handoff(domain: str, evidence: list[dict], causes: list[dict]) -> Handoff:
    confirmed: list[str] = []
    hypotheses: list[str] = []
    for i, c in enumerate(causes):
        sure = i == 0 and c.get("confidence", 0) >= 0.8 and len(c.get("evidence_refs", [])) >= 2
        (confirmed if sure else hypotheses).append(str(c.get("cause", ""))[:200])
    return Handoff(
        domain=domain,
        evidence_ids=[e["id"] for e in evidence],
        confirmed_facts=confirmed,
        hypotheses=hypotheses,
    )


def make_specialists(llm: LLM) -> dict[str, Callable[[dict[str, Any]], list[dict]]]:
    return {d: make_reason(llm, load_prompt(f"specialist_{d}")[0], agent=d) for d in DOMAINS}


def make_diagnose(
    llm: LLM,
    specialists: dict[str, Callable[[dict[str, Any]], list[dict]]],
    collect_more: Callable[[dict[str, Any], list[str]], list[dict]],
):
    def diagnose(state: dict[str, Any]) -> dict[str, Any]:
        domain = state.get("domain") or DEFAULT_DOMAIN
        evidence, causes = state.get("evidence", []), state.get("causes", [])
        note: dict[str, Any] = {"agent": f"diagnostic:{domain}", "ran": False}
        weak = (
            not causes
            or causes[0].get("category") == "unknown"
            or (causes[0].get("confidence", 0) < WEAK_CONFIDENCE)
        )
        within_budget = (
            llm.usage(state["incident_id"]).total_tokens < llm.token_budget * DIAGNOSE_BUDGET_SHARE
        )
        have = {e["source"] for e in evidence}
        options = [s for s in EXTRA_SOURCES[domain] if s not in have]
        if weak and within_budget and options:
            try:
                pick = llm.structured(
                    NextSources,
                    system=(
                        "The first diagnosis is weak. Choose up to two extra evidence sources that "
                        f"would help, ONLY from this list: {options}. Return their names."
                    ),
                    user=f"{render_evidence(evidence)}\ncauses: {causes}",
                    incident_id=state["incident_id"],
                    step="diagnose",
                    tier="cheap",
                )
                chosen = [s for s in pick.sources if s in options][:MAX_EXTRA_SOURCES]
                new = collect_more(state, chosen) if chosen else []
                if new:
                    evidence = [*evidence, *new]
                    causes = specialists[domain]({**state, "evidence": evidence})
                    note.update(ran=True, sources=chosen)
            except BudgetExceeded:
                raise
            except Exception as e:  # noqa: BLE001 - keep what we already have
                note["error"] = f"{type(e).__name__}: {e}"
        handoff = make_handoff(domain, evidence, causes).model_dump()
        return {"evidence": evidence, "causes": causes, "handoff": handoff, "diagnosis": note}

    return diagnose


def multi_agent_deps(
    llm: LLM,
    base: Deps,
    collect_more: Callable[[dict[str, Any], list[str]], list[dict]],
) -> Deps:
    """`base` (already LLM-backed for propose) plus routing, specialists and the diagnostic loop."""
    specialists = make_specialists(llm)

    def reason(state: dict[str, Any]) -> list[dict]:
        return specialists[state.get("domain") or DEFAULT_DOMAIN](state)

    return dataclasses.replace(
        base,
        route=lambda s: route_domain(s, llm),
        reason=reason,
        diagnose=make_diagnose(llm, specialists, collect_more),
    )
