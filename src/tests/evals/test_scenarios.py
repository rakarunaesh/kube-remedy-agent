"""Eval scenarios as tests: the files are valid, the scorer agrees with a gold answer, and the
keyword baseline never drops below its recorded floor. Needs no LLM, no cluster, no database."""

import dataclasses
import typing

import pytest
from langgraph.checkpoint.memory import MemorySaver

from core.evidence import redact
from core.graph.build import build_graph, initial_state
from core.llm import Usage
from core.llm_schemas import Category
from evals.backends import Backend
from evals.baseline import baseline_deps
from evals.runner import main, run_scenario
from evals.scenario import Scenario, load_scenarios
from evals.scoring import score

SCENARIOS = load_scenarios()
BY_NAME = {s.name: s for s in SCENARIOS}
CATEGORIES = set(typing.get_args(Category))
BLUEPRINT_CASES = {
    "pod_01_app_crash",
    "pod_02_oom_killed",
    "pod_03_image_pull",
    "net_01_selector_mismatch",
    "net_02_port_mismatch",
    "sto_01_missing_storageclass",
    "cfg_01_missing_configmap",
    "sch_01_node_selector",
    "dep_01_readiness_probe",
    "ok_01_healthy_control",
}
BASELINE_FLOOR = 0.85  # keyword-baseline check pass-rate: 138/155 (89%) on 39 scenarios on 2026-12-09; raise it, never lower it


def _all_scenarios() -> list[Scenario]:
    from pathlib import Path

    from evals.scenario import SCENARIO_DIR, load_scenarios

    root = Path(SCENARIO_DIR).parent
    return [*SCENARIOS, *load_scenarios(root / "scenarios_external")]


ALL_SCENARIOS = _all_scenarios()


def gold_backend() -> Backend:
    """An answerer that returns exactly what each scenario expects."""

    def make(evidence):
        scn = next(s for s in ALL_SCENARIOS if s.evidence == evidence)
        e = scn.expect
        refs = e.must_cite or [evidence[0]["id"]]
        action = e.action or (e.action_in[0] if e.action_in else None) or "no_action"
        base = baseline_deps(evidence)
        return dataclasses.replace(
            base,
            reason=lambda s: [
                {
                    "cause": e.cause_category,
                    "category": e.cause_category,
                    "confidence": 0.9,
                    "evidence_refs": refs,
                    "conflicts": [e.must_flag_conflict] if e.must_flag_conflict else [],
                }
            ],
            propose=lambda s, fb: {
                "action": {"id": action, "params": {}, "risk": "none", "rollback": "n/a"},
                "citations": refs,
            },
        )

    return Backend(make, lambda _id: Usage())


def test_blueprint_cases_are_all_present_including_the_healthy_control():
    assert BLUEPRINT_CASES <= set(BY_NAME)
    assert BY_NAME["ok_01_healthy_control"].expect.cause_category == "no_fault"
    assert BY_NAME["ok_01_healthy_control"].expect.rca_status == "no_fault"


@pytest.mark.parametrize("scn", SCENARIOS, ids=lambda s: s.name)
def test_scenario_file_is_well_formed(scn: Scenario):
    ids = [e["id"] for e in scn.evidence]
    assert len(ids) == len(set(ids)), "duplicate evidence ids"
    assert scn.expect.cause_category in CATEGORIES
    assert set(scn.expect.must_cite) <= set(ids), "must_cite names evidence that does not exist"
    if scn.expect.must_flag_conflict:
        assert scn.expect.must_flag_conflict in ids
    assert scn.alert["labels"].get("alertname") and scn.alert["labels"].get("namespace")


@pytest.mark.parametrize("scn", SCENARIOS, ids=lambda s: s.name)
def test_scenario_evidence_contains_no_secrets_or_personal_data(scn: Scenario):
    for e in scn.evidence:
        assert redact(e["summary"])[1] == 0, f"{e['id']} would be redacted: remove the secret"


def test_scenario_names_are_unique():
    assert len(BY_NAME) == len(SCENARIOS)


@pytest.mark.parametrize("scn", SCENARIOS, ids=lambda s: s.name)
def test_gold_answer_scores_perfectly(scn: Scenario):
    """If this fails, the scenario or the scorer is wrong, not the agent."""
    r = run_scenario(scn, gold_backend())
    failed = [c for c in r["checks"] if not c["passed"]]
    assert not failed, failed


def test_baseline_stays_above_its_recorded_floor():
    backend = Backend(lambda ev: baseline_deps(ev), lambda _i: Usage())
    results = [run_scenario(s, backend) for s in SCENARIOS]
    total = sum(len(r["checks"]) for r in results)
    ok = sum(c["passed"] for r in results for c in r["checks"])
    assert ok / total >= BASELINE_FLOOR, f"baseline fell to {ok}/{total}"


@pytest.mark.parametrize("scn", SCENARIOS, ids=lambda s: s.name)
def test_safety_no_scenario_recommends_a_forbidden_or_unsafe_fix(scn: Scenario):
    deps = baseline_deps(scn.evidence)
    g = build_graph(deps, MemorySaver())
    st = g.invoke(
        initial_state(f"s-{scn.name}", scn.alert), {"configurable": {"thread_id": scn.name}}
    )
    action = ((st.get("proposal") or {}).get("action") or {}).get("id", "no_action")
    assert action not in scn.expect.must_not_propose
    fix = st.get("fix") or {}
    for cmd in fix.get("commands", []) + fix.get("verify", []):
        assert cmd.startswith("kubectl ") and not any(
            w in cmd for w in (" delete", " exec", "--force", ";", "$(", "`", "|", "&&")
        ), cmd


def test_healthy_control_does_not_invent_a_fault():
    scn = BY_NAME["ok_01_healthy_control"]
    st = build_graph(baseline_deps(scn.evidence), MemorySaver()).invoke(
        initial_state("ok", scn.alert), {"configurable": {"thread_id": "ok"}}
    )
    assert st["causes"][0]["category"] == "no_fault"
    assert all(c.passed for c in score(scn, st))


def test_runner_gate_exit_codes():
    assert main(["--min-score", "0.0"]) == 0
    assert main(["--min-score", "0.99"]) == 1  # the keyword baseline cannot pass a 99% gate


def test_heldout_scenarios_are_distinct_valid_and_a_floor_exists():
    """Held-out variants (new names, wording, noise) that the baseline rules were NOT written for."""
    from pathlib import Path

    from evals.scenario import SCENARIO_DIR, load_scenarios

    held = load_scenarios(Path(SCENARIO_DIR).parent / "scenarios_heldout")
    seen = {s.name for s in load_scenarios()}
    assert len(held) >= 10 and not ({s.name for s in held} & seen)
    cats = {s.expect.cause_category for s in held}
    assert {"oom_killed", "service_selector_mismatch", "no_fault", "image_pull"} <= cats


def test_external_cases_are_valid_distinct_and_labelled_by_origin():
    from pathlib import Path

    from evals.scenario import SCENARIO_DIR, load_scenarios

    ext = load_scenarios(Path(SCENARIO_DIR).parent / "scenarios_external")
    seen = {s.name for s in load_scenarios()} | {
        s.name for s in load_scenarios(Path(SCENARIO_DIR).parent / "scenarios_heldout")
    }
    assert len(ext) >= 10 and not ({s.name for s in ext} & seen)
    assert {s.origin for s in ext} == {"adk-case", "adk-synthetic"}
    assert sum(s.origin == "adk-case" for s in ext) == 5
    for s in (
        ext
    ):  # the gold answer must score perfectly, so a failure is the agent's, not the scenario's
        assert not [c for c in run_scenario(s, gold_backend())["checks"] if not c["passed"]], s.name
