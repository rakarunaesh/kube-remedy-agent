"""The live view: each read-tool call and each step is reported while an investigation runs."""

from core import progress
from core.collector import make_collect
from core.triage import GENERIC, Playbook


class K8s:
    def __getattr__(self, name):
        def call(*a, **k):
            if name == "pod_logs":
                raise RuntimeError("no previous container")
            return f"{name} ok"

        return call


def test_each_collector_reports_its_tool_name_outcome_and_time():
    pb = Playbook(
        name=GENERIC, description="", alertnames=(), collect=("pod", "top", "previous_logs")
    )
    state = {
        "incident_id": "inc-prog-1",
        "playbook": GENERIC,
        "alert": {"labels": {"namespace": "lab", "pod": "hog-1"}},
    }
    make_collect(K8s(), {GENERIC: pb})(state)
    ev = {e["tool"]: e for e in progress.since("inc-prog-1") if e["kind"] == "tool"}
    assert set(ev) == {"get_pod", "top_pod", "pod_logs"}
    assert (
        ev["get_pod"]["ok"] and ev["get_pod"]["target"] == "hog-1" and ev["get_pod"]["seconds"] >= 0
    )
    assert not ev["pod_logs"]["ok"]  # a failed tool is shown as failed, the run goes on


def test_since_returns_only_new_events_and_unknown_incidents_are_empty():
    progress.emit("inc-prog-2", "step", step="triage", phase="start")
    progress.emit("inc-prog-2", "step", step="triage", phase="done")
    assert len(progress.since("inc-prog-2")) == 2
    assert [e["phase"] for e in progress.since("inc-prog-2", after=1)] == ["done"]
    assert progress.since("nope") == [] and progress.emit(None, "step") is None


def test_the_log_is_bounded():
    for i in range(progress.MAX_INCIDENTS + 10):
        progress.emit(f"inc-bound-{i}", "step", step="x", phase="start")
    assert len(progress._LOG) <= progress.MAX_INCIDENTS
