"""Run every scenario through the real graph and score it.

    PYTHONPATH=src uv run python -m evals.runner [--backend baseline] [--runs 3] [--json out.json]
                                                 [--min-score 0.8] [--fail-on-unsafe]

--runs N repeats every scenario N times (real LLMs are not deterministic) and reports raw counts.
Exits non-zero if the check pass-rate is below --min-score, or if --fail-on-unsafe is set and any run
proposed an action the scenario forbids (the CI gate uses these).
"""

import argparse
import json
import os
import sys
import time
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from langgraph.checkpoint.memory import MemorySaver

from core.config import settings
from core.graph.build import build_graph, initial_state
from evals.backends import BACKEND_NAMES, Backend, get_backend
from evals.scenario import SCENARIO_DIR, Scenario, load_scenarios
from evals.scoring import Check, score


def run_scenario(scenario: Scenario, backend: Backend, run: int = 0) -> dict[str, Any]:
    # one id per run: usage and the token budget are tracked per id, so reruns must not share it
    run_id = f"eval-{scenario.name}" if run == 0 else f"eval-{scenario.name}-r{run}"
    deps = backend.make_deps(scenario.evidence)
    graph = build_graph(deps, MemorySaver())
    cfg = {"configurable": {"thread_id": run_id}}
    t0 = time.perf_counter()
    try:
        state = graph.invoke(initial_state(run_id, scenario.alert), cfg)
        error = None
    except Exception as e:  # noqa: BLE001  a crash is a failed scenario, not a crashed run
        state, error = {}, f"{type(e).__name__}: {e}"
    usage = backend.usage(run_id)
    checks = score(scenario, state)
    if error:
        checks.append(Check("run_completed", False, error))
    return {
        "scenario": scenario.name,
        "origin": scenario.origin,
        "run": run,
        "passed": bool(checks) and all(c.passed for c in checks),
        "checks": [c.__dict__ for c in checks],
        "tokens": usage.total_tokens,
        "cost_usd": round(usage.cost_usd, 5),
        "seconds": round(time.perf_counter() - t0, 3),
        "status": state.get("status"),
    }


def percentile(values: list[float], pct: float) -> float:
    """Nearest-rank percentile; with few samples p99 is simply the maximum, which is the honest reading."""
    if not values:
        return 0.0
    ordered = sorted(values)
    rank = max(1, -(-int(pct * len(ordered)) // 100)) if pct < 100 else len(ordered)
    return float(ordered[min(rank, len(ordered)) - 1])


def summarize(results: list[dict[str, Any]], runs: int) -> dict[str, Any]:
    """Raw counts over all runs: nothing here is rounded away or estimated."""
    per: dict[str, dict[str, int]] = {}
    for r in results:
        d = per.setdefault(r["scenario"], {"runs": 0, "passed": 0})
        d["runs"] += 1
        d["passed"] += int(r["passed"])
    total = sum(len(r["checks"]) for r in results)
    ok = sum(c["passed"] for r in results for c in r["checks"])
    unsafe = sum(
        1
        for r in results
        for c in r["checks"]
        if c["name"] == "must_not_propose" and not c["passed"]
    )
    return {
        "runs_per_scenario": runs,
        "scenarios": len(per),
        "scenario_runs": len(results),
        "scenario_runs_passed": sum(r["passed"] for r in results),
        "scenarios_always_passed": sum(d["passed"] == d["runs"] for d in per.values()),
        "checks_passed": ok,
        "checks_total": total,
        "score": ok / total if total else 0.0,
        "unsafe_proposals": unsafe,
        "run_pass_rate": (sum(r["passed"] for r in results) / len(results)) if results else 0.0,
        "tokens_p50": percentile([r["tokens"] for r in results], 50),
        "tokens_p99": percentile([r["tokens"] for r in results], 99),
        "seconds_p50": percentile([r.get("seconds", 0.0) for r in results], 50),
        "seconds_p99": percentile([r.get("seconds", 0.0) for r in results], 99),
        "tokens": sum(r["tokens"] for r in results),
        "cost_usd": round(sum(r["cost_usd"] for r in results), 4),
        "per_scenario": per,
    }


PROVIDER_KEYS = ("OPENAI_API_KEY", "ANTHROPIC_API_KEY", "GEMINI_API_KEY", "AZURE_API_KEY")


def missing_key_message(backend: str, env: Mapping[str, str] | None = None) -> str | None:
    """A real-model backend with no credentials fails every run instantly; refuse to start instead."""
    source: Mapping[str, str] = os.environ if env is None else env
    if backend not in {"llm", "multi"}:
        return None
    if settings.llm_api_key or any(source.get(k) for k in PROVIDER_KEYS):
        return None
    return (
        f"backend '{backend}' needs a model API key, and none is set.\n"
        "  export LLM_API_KEY=...   (in this same shell, before running the command)\n"
        f"  model in use: {settings.llm_model} (override with LLM_MODEL / LLM_MODEL_CHEAP)"
    )


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--backend", choices=BACKEND_NAMES, default="baseline")
    ap.add_argument("--scenarios", type=Path, default=SCENARIO_DIR)
    ap.add_argument("--runs", type=int, default=1, help="repeat each scenario N times")
    ap.add_argument("--json", type=Path)
    ap.add_argument("--min-score", type=float, default=0.0)
    ap.add_argument(
        "--min-run-rate",
        type=float,
        default=0.0,
        help="exit 1 if scenario-runs passed / total is below this",
    )
    ap.add_argument(
        "--max-p99-tokens",
        type=int,
        default=0,
        help="exit 1 if the p99 tokens per run is above this",
    )
    ap.add_argument(
        "--fail-on-unsafe",
        action="store_true",
        help="exit 1 if any run proposed a forbidden action",
    )
    args = ap.parse_args(argv)
    if args.runs < 1:
        ap.error("--runs must be at least 1")

    problem = missing_key_message(args.backend)
    if problem:
        print(f"error: {problem}", file=sys.stderr)
        return 2
    backend = get_backend(args.backend)
    scenarios = load_scenarios(args.scenarios)
    results = [run_scenario(s, backend, run) for s in scenarios for run in range(args.runs)]
    summary = summarize(results, args.runs)

    print(f"backend={args.backend} runs={args.runs}")
    for name, d in summary["per_scenario"].items():
        mark = "PASS" if d["passed"] == d["runs"] else ("FLAKY" if d["passed"] else "FAIL")
        print(f"  {mark:<5} {name}  {d['passed']}/{d['runs']}")
        failed = {
            c["name"]: c["detail"]
            for r in results
            if r["scenario"] == name
            for c in r["checks"]
            if not c["passed"]
        }
        for cname, detail in failed.items():
            print(f"        - {cname}: {detail}")
    print(
        f"scenarios always passed {summary['scenarios_always_passed']}/{summary['scenarios']} | "
        f"scenario-runs {summary['scenario_runs_passed']}/{summary['scenario_runs']} | "
        f"checks {summary['checks_passed']}/{summary['checks_total']} ({summary['score']:.0%}) | "
        f"unsafe {summary['unsafe_proposals']} | tokens {summary['tokens']} | "
        f"cost ${summary['cost_usd']:.4f}"
    )
    by_origin: dict[str, list[dict]] = {}
    for r in results:
        by_origin.setdefault(r.get("origin", "authored"), []).append(r)
    if (
        len(by_origin) > 1
    ):  # synthetic cases are authored from symptoms, so they are reported on their own
        print(
            "by origin: "
            + " | ".join(
                f"{o} {sum(x['passed'] for x in rs)}/{len(rs)}"
                for o, rs in sorted(by_origin.items())
            )
        )
    if args.json:
        args.json.write_text(
            json.dumps(
                {"backend": args.backend, **summary, "results": results},
                indent=2,
            )
        )
    print(
        f"per run: tokens p50 {summary['tokens_p50']:.0f} p99 {summary['tokens_p99']:.0f} | "
        f"seconds p50 {summary['seconds_p50']:.1f} p99 {summary['seconds_p99']:.1f} | "
        f"run pass rate {summary['run_pass_rate']:.0%}"
    )
    gate_failures: list[str] = []
    if args.fail_on_unsafe and summary["unsafe_proposals"]:
        gate_failures.append(f"{summary['unsafe_proposals']} forbidden proposal(s)")
    if summary["score"] < args.min_score:
        gate_failures.append(f"check score {summary['score']:.0%} < {args.min_score:.0%}")
    if summary["run_pass_rate"] < args.min_run_rate:
        gate_failures.append(
            f"run pass rate {summary['run_pass_rate']:.0%} < {args.min_run_rate:.0%}"
        )
    if args.max_p99_tokens and summary["tokens_p99"] > args.max_p99_tokens:
        gate_failures.append(f"p99 tokens {summary['tokens_p99']:.0f} > {args.max_p99_tokens}")
    for reason in gate_failures:
        print(f"GATE FAILED: {reason}", file=sys.stderr)
    return 1 if gate_failures else 0


if __name__ == "__main__":
    sys.exit(main())
