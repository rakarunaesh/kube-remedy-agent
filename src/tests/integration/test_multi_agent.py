"""Specialists inside the fixed graph: routing, bounded diagnosis, typed hand-off, safe failure."""

import dataclasses
from types import SimpleNamespace

import pytest
from langgraph.checkpoint.memory import MemorySaver

from core.agents import (
    EXTRA_SOURCES,
    MAX_EXTRA_SOURCES,
    make_handoff,
    multi_agent_deps,
    route_domain,
)
from core.graph.build import build_graph, initial_state
from core.graph.stubs import StubBackend
from core.llm import BudgetExceeded
from core.llm_schemas import Cause, CauseList

pytestmark = pytest.mark.integration


def causes(category, conf, refs):
    return CauseList(
        causes=[Cause(cause=f"{category}!", category=category, confidence=conf, evidence_refs=refs)]
    )


class ScriptedLLM:
    token_budget = 60_000

    def __init__(self, reasons, pick=None, fail_pick=False, used=0):
        self.reasons, self.pick, self.fail_pick, self.used = list(reasons), pick, fail_pick, used
        self.steps: list[str] = []
        self.systems: list[str] = []

    def usage(self, _id):
        return SimpleNamespace(total_tokens=self.used)

    def structured(self, schema, *, system, step, **_):
        self.steps.append(step)
        self.systems.append(system)
        if step == "reason":
            return self.reasons.pop(0)
        if step == "diagnose":
            if self.fail_pick:
                raise RuntimeError("model down")
            return schema(sources=self.pick or [])
        raise AssertionError(step)


def run(llm, collect_more=None, playbook="service_no_endpoints"):
    stub = StubBackend()
    base = dataclasses.replace(stub.deps(), triage=lambda s: playbook)
    deps = multi_agent_deps(llm, base, collect_more or (lambda s, src: []))
    graph = build_graph(deps, MemorySaver())
    alert = {
        "labels": {
            "alertname": "ServiceNoEndpoints",
            "namespace": "boutique-lab",
            "service": "web",
            "env": "prod",
        }
    }
    return graph.invoke(initial_state("i1", alert), {"configurable": {"thread_id": "i1"}})


def test_routing_is_by_playbook_then_labels():
    assert route_domain({"playbook": "oom"}) == "workload"
    assert route_domain({"playbook": "service_no_endpoints"}) == "network"
    assert route_domain({"playbook": "unschedulable"}) == "cluster"
    assert (
        route_domain({"playbook": "generic", "alert": {"labels": {"service": "web"}}}) == "network"
    )
    assert route_domain({"playbook": "generic", "alert": {"labels": {"pod": "p"}}}) == "workload"


def test_confident_first_answer_skips_the_diagnostic_loop_and_uses_the_domain_prompt():
    llm = ScriptedLLM([causes("service_selector_mismatch", 0.9, ["ev-1", "ev-2"])])
    out = run(llm)
    assert out["domain"] == "network" and "NETWORK specialist" in llm.systems[0]
    assert llm.steps == ["reason"] and out["diagnosis"]["ran"] is False
    assert out["handoff"]["confirmed_facts"] and out["handoff"]["domain"] == "network"
    who = [e["actor"] for e in out["audit"]]
    assert "network-specialist" in who and "diagnostic:network" in who


def test_weak_answer_triggers_one_bounded_followup_with_new_evidence():
    asked = []

    def more(state, sources):
        asked.append(sources)
        return [{"id": "ev-9", "source": sources[0], "summary": "selector app=wbe, pods app=web"}]

    llm = ScriptedLLM(
        [
            causes("unknown", 0.2, ["ev-1"]),
            causes("service_selector_mismatch", 0.9, ["ev-1", "ev-9"]),
        ],
        pick=["endpoints", "pods", "networkpolicies", "not-allowlisted"],
    )
    out = run(llm, more)
    assert llm.steps == ["reason", "diagnose", "reason"]
    assert asked == [["endpoints", "pods"]]  # capped at two, off-list name dropped
    assert any(e["id"] == "ev-9" for e in out["evidence"])
    assert out["causes"][0]["category"] == "service_selector_mismatch"


def test_followup_failure_keeps_the_first_answer_and_still_reaches_a_final_step():
    llm = ScriptedLLM([causes("unknown", 0.2, ["ev-1"])], fail_pick=True)
    out = run(llm)
    assert "model down" in out["diagnosis"]["error"]
    assert out["causes"][0]["category"] == "unknown"
    assert out["status"] in {"rca_only", "escalated"}  # the checks and the report still run


def test_no_followup_when_the_incident_budget_is_half_spent():
    llm = ScriptedLLM([causes("unknown", 0.2, ["ev-1"])], used=40_000)
    out = run(llm)
    assert llm.steps == ["reason"] and out["diagnosis"]["ran"] is False


def test_budget_exceeded_is_not_swallowed():
    class Broke(ScriptedLLM):
        def structured(self, schema, *, system, step, **kw):
            if step == "diagnose":
                raise BudgetExceeded("over")
            return super().structured(schema, system=system, step=step, **kw)

    with pytest.raises(BudgetExceeded):
        run(Broke([causes("unknown", 0.2, ["ev-1"])]))


def test_extra_sources_are_all_known_read_only_collectors_and_handoff_is_typed():
    from core.collector import COLLECTORS

    for d, names in EXTRA_SOURCES.items():
        assert set(names) <= set(COLLECTORS), d
    assert MAX_EXTRA_SOURCES == 2
    h = make_handoff(
        "workload",
        [{"id": "ev-1"}],
        [
            {"cause": "a", "confidence": 0.9, "evidence_refs": ["ev-1", "ev-2"]},
            {"cause": "b", "confidence": 0.5, "evidence_refs": ["ev-1"]},
        ],
    )
    assert h.confirmed_facts == ["a"] and h.hypotheses == ["b"] and h.evidence_ids == ["ev-1"]


def test_build_live_wires_the_multi_pipeline_only_when_asked():
    from core.live import build_live
    from tests.fakes import FakeK8s

    llm = ScriptedLLM([])
    assert build_live(k8s=FakeK8s(), llm=llm).deps.route is None
    live = build_live(k8s=FakeK8s(), llm=llm, pipeline="multi")
    assert live.deps.route is not None and live.deps.diagnose is not None
