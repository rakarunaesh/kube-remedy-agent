"""Per-tool latency: every allowed call is followed by a `call_done` audit record with its duration."""

import json
from itertools import count

import pytest

from auth.context import current_identity
from gateway import audit, middleware
from gateway.middleware import guard
from gateway.policy import Policy
from mcp_server.k8s.common import KubectlError

pytestmark = pytest.mark.unit

POLICY = Policy({"agent": {"get_pod", "list_pods"}}, set())


@pytest.fixture
def clock(monkeypatch):
    """perf_counter advances 0.25 s per reading, so each call measures exactly 250 ms."""
    ticks = count()
    monkeypatch.setattr(middleware.time, "perf_counter", lambda: next(ticks) * 0.25)


def run(fn, identity="agent"):
    sink = audit.MemorySink()
    token = current_identity.set(identity)
    try:
        wrapped = guard(fn, POLICY, sink)
        try:
            out = wrapped("lab")
        except Exception as e:  # noqa: BLE001  the unhandled-exception test wants to inspect it
            out = e
    finally:
        current_identity.reset(token)
    return out, sink.records


def test_an_allowed_call_writes_a_decision_then_a_completion_with_the_duration(clock):
    def get_pod(namespace: str) -> str:
        return "{}"

    out, recs = run(get_pod)
    assert out == "{}"
    assert [r["event"] for r in recs] == ["decision", "call_done"]
    decision, done = recs
    assert decision["rid"] == done["rid"] and decision["rid"]
    assert done["tool"] == "get_pod" and done["identity"] == "agent"
    assert done["duration_ms"] == 250.0 and done["outcome"] == "ok"
    assert "decision" not in done  # a completion is not a policy decision


def test_a_denied_call_has_no_completion_because_nothing_ran(clock):
    ran = []

    def get_pod(namespace: str) -> str:
        ran.append(namespace)
        return "{}"

    _, recs = run(get_pod, identity="somebody-else")
    assert [r["event"] for r in recs] == ["decision"] and recs[0]["decision"] == "deny"
    assert ran == []


@pytest.mark.parametrize(
    ("raised", "outcome"),
    [
        (ValueError("bad"), "invalid_argument"),
        (KubectlError("pods is Forbidden"), "forbidden"),
        (KubectlError('pods "x" not found'), "not_found"),
        (KubectlError("connection refused"), "kubectl_error"),
    ],
)
def test_handled_failures_record_their_kind_and_still_time_the_call(clock, raised, outcome):
    def get_pod(namespace: str) -> str:
        raise raised

    out, recs = run(get_pod)
    assert json.loads(out)["error"] == outcome
    assert recs[-1]["event"] == "call_done"
    assert recs[-1]["outcome"] == outcome and recs[-1]["duration_ms"] == 250.0


def test_an_unhandled_exception_is_timed_as_exception_and_still_propagates(clock):
    def get_pod(namespace: str) -> str:
        raise RuntimeError("boom")

    out, recs = run(get_pod)
    assert isinstance(out, RuntimeError)  # behaviour unchanged: the gateway does not swallow it
    assert recs[-1]["outcome"] == "exception" and recs[-1]["duration_ms"] == 250.0


def test_latency_by_tool_aggregates_calls_errors_and_percentiles():
    def done(tool, ms, outcome="ok"):
        return audit.completion("agent", tool, "id", ms, outcome)

    recs = [audit.record("agent", "get_pod", {}, True, "ok", "id")]  # decisions are ignored
    recs += [done("get_pod", ms) for ms in (10, 20, 30, 40)] + [done("get_pod", 500, "forbidden")]
    recs += [done("list_pods", 5)]
    stats = audit.latency_by_tool(recs)
    assert list(stats) == ["get_pod", "list_pods"]  # slowest p95 first
    assert stats["get_pod"] == {
        "calls": 5,
        "errors": 1,
        "mean_ms": 120.0,
        "p50_ms": 30,
        "p95_ms": 500,
        "max_ms": 500,
    }
    assert stats["list_pods"]["calls"] == 1 and stats["list_pods"]["errors"] == 0


def test_latency_by_tool_with_no_completions_is_empty():
    assert audit.latency_by_tool([]) == {}
    assert audit.latency_by_tool([audit.record("a", "t", {}, True, "ok")]) == {}


def test_records_are_read_back_from_server_log_lines():
    rec = audit.completion("agent", "get_pod", "abc", 12.5, "ok")
    lines = [
        "INFO uvicorn.error started",
        f"INFO kubeops.gateway.audit {json.dumps(rec)}",
        "INFO kubeops.gateway.audit {not json",
        "",
    ]
    assert audit.records_from_log(lines) == [rec]


def test_request_ids_are_unique_cheap_and_shared_by_a_calls_two_records():
    ids = [audit.new_rid() for _ in range(1000)]
    assert len(set(ids)) == 1000
    boot = ids[0].split("-")[0]
    assert all(i.split("-")[0] == boot for i in ids)  # one prefix per process, then a counter
