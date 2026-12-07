import uuid

from langgraph.checkpoint.memory import MemorySaver
from langgraph.types import Command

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


def approval_payload(out):
    return out["__interrupt__"][0].value


def events(state):
    return [e["event"] for e in state["audit"]]


def approve(out, **kw):
    return {
        "decision": "approve",
        "approver": "alice",
        "action_hash": approval_payload(out)["action_hash"],
        **kw,
    }


def test_happy_path_pauses_then_resumes_and_resolves():
    be = StubBackend()
    g = build_graph(be.deps(), MemorySaver())
    out, cfg = start(g)
    assert "__interrupt__" in out and be.executions == []  # nothing ran before approval
    assert approval_payload(out)["proposal"]["action"]["id"] == "rollout_restart"
    final = g.invoke(Command(resume=approve(out)), cfg)
    assert final["status"] == "resolved" and len(be.executions) == 1
    ev = events(final)
    assert ev.index("approval") < ev.index("execute") < ev.index("verify")
    assert be.notifications.count("approval_requested") == 1  # not duplicated on resume


def test_reject_escalates_without_executing():
    be = StubBackend()
    g = build_graph(be.deps(), MemorySaver())
    _out, cfg = start(g)
    final = g.invoke(
        Command(resume={"decision": "reject", "approver": "bob", "reason": "too risky"}), cfg
    )
    assert final["status"] == "escalated" and "too risky" in final["escalation_reason"]
    assert be.executions == []


def test_stale_or_altered_approval_is_rejected():
    be = StubBackend()
    g = build_graph(be.deps(), MemorySaver())
    _out, cfg = start(g)
    final = g.invoke(
        Command(resume={"decision": "approve", "approver": "eve", "action_hash": "deadbeef"}), cfg
    )
    assert final["status"] == "escalated" and "mismatch" in final["escalation_reason"]
    assert be.executions == []


def test_policy_blocks_disallowed_action_rca_only():
    be = StubBackend(action_id="scale")  # prod allows only rollout_restart
    g = build_graph(be.deps(), MemorySaver())
    out, _ = start(g)
    assert "__interrupt__" not in out and out["status"] == "rca_only" and be.executions == []


def test_unknown_environment_is_denied_by_default():
    g = build_graph(StubBackend().deps(), MemorySaver())
    out, _ = start(g, env="staging-x")
    assert out["status"] == "rca_only"


def test_dev_auto_executes_without_approval():
    be = StubBackend()
    g = build_graph(be.deps(), MemorySaver())
    out, _ = start(g, env="dev")
    assert "__interrupt__" not in out and out["status"] == "resolved" and len(be.executions) == 1


def test_hallucinated_citation_is_caught_and_regenerated():
    be = StubBackend(hallucinate_first=True)
    g = build_graph(be.deps(), MemorySaver())
    out, _cfg = start(g)
    assert "__interrupt__" in out and be.propose_calls == 2  # bad first, fixed second
    assert next(e for e in out["audit"] if e["event"] == "ground_check")["detail"]["problems"]


def test_persistent_hallucination_escalates_before_any_human_or_action():
    be = StubBackend(hallucinate_always=True)
    g = build_graph(be.deps(), MemorySaver(), max_propose=2)
    out, _ = start(g)
    assert out["status"] == "escalated" and "__interrupt__" not in out
    assert be.executions == [] and be.propose_calls == 2


def test_verify_failure_retries_with_new_approval_then_resolves():
    be = StubBackend(healthy_after_executions=2)
    g = build_graph(be.deps(), MemorySaver(), max_attempts=2)
    out, cfg = start(g)
    out = g.invoke(Command(resume=approve(out)), cfg)
    assert "__interrupt__" in out  # second cycle needs a fresh approval
    final = g.invoke(Command(resume=approve(out)), cfg)
    assert final["status"] == "resolved" and len(be.executions) == 2


def test_retry_cap_escalates():
    be = StubBackend(healthy_after_executions=99)
    g = build_graph(be.deps(), MemorySaver(), max_attempts=2)
    out, cfg = start(g)
    out = g.invoke(Command(resume=approve(out)), cfg)
    final = g.invoke(Command(resume=approve(out)), cfg)
    assert final["status"] == "escalated" and len(be.executions) == 2


def test_resume_survives_process_restart_on_postgres():
    tid = f"pg-{uuid.uuid4().hex[:8]}"
    be = StubBackend()
    with postgres_saver() as saver:  # "process 1": run until approval, then die
        out, cfg = start(build_graph(be.deps(), saver), tid=tid)
        payload = approval_payload(out)
    be2 = StubBackend()
    with postgres_saver() as saver2:  # "process 2": brand-new graph and connection
        g2 = build_graph(be2.deps(), saver2)
        final = g2.invoke(
            Command(
                resume={
                    "decision": "approve",
                    "approver": "alice",
                    "action_hash": payload["action_hash"],
                }
            ),
            cfg,
        )
    assert final["status"] == "resolved" and len(be2.executions) == 1 and be.executions == []


def test_guidance_replans_once_then_escalates_at_cap():
    be = StubBackend()
    g = build_graph(be.deps(), MemorySaver())
    out, cfg = start(g)
    out = g.invoke(
        Command(resume={"decision": "guidance", "guidance": "smaller", "approver": "a"}), cfg
    )
    assert "__interrupt__" in out and be.feedback_seen[-1] == ["human guidance: smaller"]
    out = g.invoke(
        Command(resume={"decision": "guidance", "guidance": "again", "approver": "a"}), cfg
    )
    assert out["status"] == "escalated" and be.executions == []
