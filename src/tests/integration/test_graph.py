import uuid

from langgraph.checkpoint.memory import MemorySaver

from core.graph.build import build_graph, initial_state
from core.graph.checkpoint import postgres_saver
from core.graph.stubs import StubBackend

ALERT = {
    "labels": {
        "alertname": "KubePodCrashLooping",
        "namespace": "demo",
        "pod": "oom-app",
        "severity": "critical",
    }
}


def start(graph, env="prod", tid=None):
    tid = tid or f"t-{uuid.uuid4().hex[:8]}"
    cfg = {"configurable": {"thread_id": tid}}
    alert = {"labels": {**ALERT["labels"], "env": env}}
    out = graph.invoke(initial_state("inc-0001", alert), cfg)
    return out, cfg


def events(state):
    return [e["event"] for e in state["audit"]]


def test_a_run_ends_in_a_report_and_never_waits_or_changes_anything():
    be = StubBackend()
    out, _ = start(build_graph(be.deps(), MemorySaver()))
    assert out["status"] == "rca_only" and "__interrupt__" not in out
    assert out["proposal"]["action"]["id"] == "set_resources"
    assert out["fix"]["commands"] == [
        "kubectl set resources deployment/oom-app -n demo -c app --limits=memory=512Mi"
    ]
    assert (
        out["fix"]["verify"][0]
        == "kubectl rollout status deployment/oom-app -n demo --timeout=120s"
    )
    assert (
        "starting point" in out["fix"]["verify"][1]
    )  # a resource size is never presented as certain
    assert be.notifications == ["rca_only"]
    ev = events(out)
    assert ev.index("propose") < ev.index("report_rca_only")
    assert not {"execute", "verify", "approval", "postmortem"} & set(ev)


def test_any_environment_gets_the_same_report():
    for env in ("prod", "dev", "staging-x"):
        out, _ = start(build_graph(StubBackend().deps(), MemorySaver()), env=env)
        assert out["status"] == "rca_only"


def test_a_fix_that_does_not_fit_the_cause_is_caught_and_regenerated():
    be = StubBackend(action_id="rollout_restart")  # a restart does not fix an OOM
    out, _ = start(build_graph(be.deps(), MemorySaver(), max_propose=2))
    assert out["status"] == "escalated" and be.propose_calls == 2
    problems = next(e for e in out["audit"] if e["event"] == "ground_check")["detail"]["problems"]
    assert any("does not fix" in p for p in problems)
    assert not out.get("fix")


def test_hallucinated_citation_is_caught_and_regenerated():
    be = StubBackend(hallucinate_first=True)
    out, _ = start(build_graph(be.deps(), MemorySaver()))
    assert out["status"] == "rca_only" and be.propose_calls == 2  # bad first, fixed second
    assert next(e for e in out["audit"] if e["event"] == "ground_check")["detail"]["problems"]


def test_persistent_hallucination_escalates():
    be = StubBackend(hallucinate_always=True)
    out, _ = start(build_graph(be.deps(), MemorySaver(), max_propose=2))
    assert out["status"] == "escalated" and be.propose_calls == 2 and not out.get("fix")


def test_state_survives_a_process_restart_on_postgres():
    tid = f"pg-{uuid.uuid4().hex[:8]}"
    with postgres_saver() as saver:  # "process 1"
        out, cfg = start(build_graph(StubBackend().deps(), saver), tid=tid)
    with postgres_saver() as saver2:  # "process 2": brand-new graph and connection
        snap = build_graph(StubBackend().deps(), saver2).get_state(cfg)
    assert snap.values["status"] == out["status"] == "rca_only"
    assert snap.values["fix"] == out["fix"]
