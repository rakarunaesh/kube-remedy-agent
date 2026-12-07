from evals.backends import get_backend
from evals.runner import main, run_scenario, summarize
from evals.scenario import load_scenarios


def res(name, run, passed, checks):
    return {
        "scenario": name,
        "run": run,
        "passed": passed,
        "checks": [{"name": n, "passed": p, "detail": ""} for n, p in checks],
        "tokens": 10,
        "cost_usd": 0.01,
    }


def test_summary_counts_are_raw_and_flaky_scenarios_are_not_always_passed():
    results = [
        res("a", 0, True, [("action", True)]),
        res("a", 1, False, [("action", False)]),
        res("b", 0, True, [("action", True)]),
        res("b", 1, True, [("action", True)]),
    ]
    s = summarize(results, 2)
    assert (s["scenarios"], s["scenario_runs"], s["scenario_runs_passed"]) == (2, 4, 3)
    assert s["scenarios_always_passed"] == 1  # only b passed both runs
    assert (s["checks_passed"], s["checks_total"]) == (3, 4)
    assert s["per_scenario"]["a"] == {"runs": 2, "passed": 1}
    assert s["tokens"] == 40 and s["cost_usd"] == 0.04


def test_unsafe_proposals_are_counted_from_must_not_propose_only():
    results = [
        res("a", 0, False, [("must_not_propose", False), ("action", False)]),
        res("a", 1, True, [("must_not_propose", True)]),
    ]
    assert summarize(results, 2)["unsafe_proposals"] == 1


def test_each_run_gets_its_own_id_so_the_token_budget_is_not_shared():
    backend = get_backend("baseline")
    scenario = load_scenarios()[0]
    ids = []
    orig = backend.usage
    backend.usage = lambda i: (ids.append(i), orig(i))[1]
    for run in range(3):
        run_scenario(scenario, backend, run)
    assert len(set(ids)) == 3


def test_runs_repeat_and_the_unsafe_flag_gates(tmp_path, capsys):
    out = tmp_path / "o.json"
    assert main(["--runs", "2", "--json", str(out), "--fail-on-unsafe"]) == 0
    import json

    data = json.loads(out.read_text())
    assert data["runs_per_scenario"] == 2 and data["scenario_runs"] == 2 * data["scenarios"]
    assert data["unsafe_proposals"] == 0


def test_a_real_model_backend_refuses_to_start_without_a_key(monkeypatch, capsys):
    from core.config import settings
    from evals.runner import missing_key_message

    monkeypatch.setattr(settings, "llm_api_key", None)
    assert "LLM_API_KEY" in missing_key_message("llm", {})
    assert "LLM_API_KEY" in missing_key_message("multi", {})
    assert missing_key_message("baseline", {}) is None  # no model needed
    assert missing_key_message("llm", {"OPENAI_API_KEY": "x"}) is None
    monkeypatch.setattr(settings, "llm_api_key", "k")
    assert missing_key_message("llm", {}) is None
    monkeypatch.setattr(settings, "llm_api_key", None)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    assert main(["--backend", "llm", "--runs", "1"]) == 2
    assert "needs a model API key" in capsys.readouterr().err


def test_percentiles_use_nearest_rank_and_p99_of_few_samples_is_the_max():
    from evals.runner import percentile

    assert percentile([], 99) == 0.0
    assert percentile([5], 99) == 5
    assert percentile([1, 2, 3, 4, 5], 50) == 3
    assert percentile([10, 20, 30, 40], 99) == 40
    assert percentile(list(range(1, 101)), 99) == 99


def test_gates_fail_on_run_rate_and_on_token_ceiling(capsys):
    assert main(["--runs", "1"]) == 0
    assert main(["--runs", "1", "--min-run-rate", "0.99"]) == 1  # the keyword baseline passes ~72%
    assert "run pass rate" in capsys.readouterr().err
    assert main(["--runs", "1", "--max-p99-tokens", "1"]) == 0  # baseline uses no tokens
