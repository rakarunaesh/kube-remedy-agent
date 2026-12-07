"""What a trace records is what the LLM was sent, so a secret must never be in that request."""

import json

from core.collector import make_collect
from core.llm import LLM
from core.llm_nodes import make_reason
from core.triage import load_playbooks
from tests.fakes import FakeK8s
from tests.unit.test_llm import CAUSES, fake

STATE = {
    "incident_id": "inc-1",
    "attempts": 1,
    "playbook": "oom",
    "alert": {"labels": {"alertname": "ContainerOOMKilled", "namespace": "shop", "pod": "p-1"}},
}


def test_a_secret_in_the_cluster_never_reaches_the_llm_request():
    evidence = make_collect(FakeK8s(), load_playbooks())(
        STATE
    )  # FakeK8s describe has DB_PASSWORD=hunter2
    comp = fake(CAUSES)
    llm = LLM("m", completion=comp, cost_fn=lambda r: 0.0)
    make_reason(llm)({**STATE, "evidence": evidence})
    sent = json.dumps(comp.calls[0]["messages"])
    assert "hunter2" not in sent and "REDACTED" in sent


def test_specialists_are_distinguishable_in_traces():
    comp = fake(CAUSES, CAUSES)
    llm = LLM("m", completion=comp, cost_fn=lambda r: 0.0)
    ev = [{"id": "ev-1", "source": "pod", "summary": "x"}]
    make_reason(llm)({**STATE, "evidence": ev})
    make_reason(llm, "addendum", agent="network")({**STATE, "evidence": ev})
    assert [c["metadata"]["generation_name"] for c in comp.calls] == ["reason", "reason"]
    assert [c["metadata"]["agent"] for c in comp.calls] == ["single", "network"]
    assert "agent:network" in comp.calls[1]["metadata"]["tags"]
    assert not any(t.startswith("agent:") for t in comp.calls[0]["metadata"]["tags"])
