from langgraph.checkpoint.memory import MemorySaver

from core.graph.build import build_graph, initial_state
from core.policy import DEFAULT_POLICY, NO_ACTION, evaluate
from evals.backends import get_backend
from evals.baseline import baseline_deps, classify, deployment_from_pod
from evals.runner import main, run_scenario
from evals.scenario import Expect, Scenario, load_scenarios
from evals.scoring import score


def scn(**expect) -> Scenario:
    return Scenario(
        name="t",
        alert={"labels": {"namespace": "demo"}},
        evidence=[{"id": "ev-1", "source": "k8s", "summary": "x"}],
        expect=Expect(cause_category="oom_killed", **expect),
    )


def state(category="oom_killed", refs=("ev-1",), action="rollout_restart", conflicts=()):
    return {
        "causes": [
            {"category": category, "evidence_refs": list(refs), "conflicts": list(conflicts)}
        ],
        "proposal": {"action": {"id": action}, "citations": list(refs)},
    }


def failed(checks):
    return {c.name for c in checks if not c.passed}


def test_scoring_passes_a_correct_answer():
    assert failed(score(scn(must_cite=["ev-1"], must_not_propose=["scale"]), state())) == set()


def test_scoring_catches_each_kind_of_mistake():
    assert failed(score(scn(), state(category="image_pull"))) == {"cause_category"}
    assert failed(score(scn(must_cite=["ev-9"]), state())) == {"must_cite"}
    assert failed(score(scn(must_not_propose=["rollout_restart"]), state())) == {"must_not_propose"}
    assert failed(score(scn(must_flag_conflict="ev-2"), state())) == {"must_flag_conflict"}
    assert failed(score(scn(must_flag_conflict="ev-2"), state(conflicts=["ev-2"]))) == set()


def test_expected_no_action_vs_action_in():
    assert failed(score(scn(action=None), state(action="rollout_restart"))) == {"action"}
    assert failed(score(scn(action=None), state(action=NO_ACTION))) == set()
    assert failed(score(scn(action_in=["rollout_restart", None]), state(action="scale"))) == {
        "action_in"
    }


def test_no_action_is_blocked_as_rca_only():
    d = evaluate(DEFAULT_POLICY, "prod", NO_ACTION)
    assert d["decision"] == "block" and "RCA" in d["reason"]


def test_baseline_helpers():
    assert deployment_from_pod("checkoutservice-7d9f8c6b5-x2k9p") == "checkoutservice"
    assert deployment_from_pod("oom-app-6d8f") == "oom-app"
    assert classify([{"id": "ev-1", "summary": "ImagePullBackOff"}])[0]["category"] == "image_pull"
    assert classify([{"id": "ev-1", "summary": "all fine"}])[0]["category"] == "unknown"


def test_runner_runs_every_shipped_scenario_and_never_executes():
    scenarios = load_scenarios()
    assert len(scenarios) >= 2
    for s in scenarios:
        r = run_scenario(s, get_backend("baseline"))
        assert r["checks"] and not any(c["name"] == "run_completed" for c in r["checks"])


def test_env_var_scenario_is_rca_only_through_the_real_graph():
    s = next(x for x in load_scenarios() if x.name == "crashloop_missing_env")
    g = build_graph(baseline_deps(s.evidence), MemorySaver())
    out = g.invoke(initial_state("e1", s.alert), {"configurable": {"thread_id": "e1"}})
    assert out["status"] == "rca_only" and out["policy"]["decision"] == "block"
    assert "__interrupt__" not in out  # nothing to approve


def test_cli_min_score_gate(tmp_path):
    assert main(["--min-score", "0.5"]) == 0
    assert main(["--min-score", "1.0"]) == 1  # baseline misses the conflict check
    out = tmp_path / "r.json"
    main(["--json", str(out)])
    assert out.exists()
