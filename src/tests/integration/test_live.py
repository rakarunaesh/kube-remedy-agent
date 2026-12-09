import json

from langgraph.checkpoint.memory import MemorySaver

from core.db import SessionLocal
from core.evidence_store import EvidenceStore
from core.graph.build import build_graph, initial_state
from core.live import build_live
from core.llm import LLM, Usage
from core.runner import Runner
from evals.replay import replay
from tests.fakes import FakeK8s
from tests.unit.test_llm import CAUSES, fake

PROPOSE_RESOURCES = json.dumps(
    {
        "action": {
            "id": "set_resources",
            "params": {"namespace": "shop", "deployment": "checkout", "memory_limit": "512Mi"},
        },
        "citations": ["ev-1"],
        "rationale": "Deployment shop/checkout was OOMKilled",
    }
)
ALERT = {
    "labels": {
        "alertname": "ContainerOOMKilled",
        "namespace": "shop",
        "pod": "checkout-abc",
        "env": "prod",
    }
}


FIRING = {"status": "firing", "alerts": [{"status": "firing", "labels": ALERT["labels"]}]}


def test_live_backend_diagnoses_and_recommends_but_never_acts(client):
    llm = LLM("m", completion=fake(CAUSES, PROPOSE_RESOURCES), cost_fn=lambda r: 0.001)
    live = build_live(k8s=FakeK8s(), llm=llm)
    g = build_graph(live.deps, MemorySaver())
    out = g.invoke(initial_state("inc-live", ALERT), {"configurable": {"thread_id": "inc-live"}})
    # the fix is rendered as text for a human; the graph has no node that could run it
    assert out["playbook"] == "oom" and out["status"] == "rca_only"
    assert out["fix"]["commands"] == [
        "kubectl set resources deployment/checkout -n shop --limits=memory=512Mi"
    ]
    assert out["evidence"][0]["source"] == "owner"
    assert len(EvidenceStore(SessionLocal).load("inc-live")) == 7  # raw evidence saved for replay
    assert live.usage("inc-live").total_tokens == 240


def test_replay_reruns_reasoning_on_saved_evidence(client):
    client.post(
        "/webhooks/alertmanager",
        json=FIRING,
        headers={"X-API-Key": "change-me"},
    )
    store = EvidenceStore(SessionLocal)
    from core.evidence_store import RawEvidence

    store.save(
        "inc-0001",
        0,
        [RawEvidence("ev-1", "describe", "describe", "Last State: OOMKilled exit code 137")],
    )
    out = replay("inc-0001", "baseline")
    assert out["causes"][0]["category"] == "oom_killed"


def test_usage_is_recorded_on_the_incident(client, stub):
    from api.main import app
    from api.runtime import get_runner

    runner = Runner(
        build_graph(stub.deps(), MemorySaver()),
        SessionLocal,
        usage=lambda _id: Usage(prompt_tokens=100, completion_tokens=20, cost_usd=0.0123),
    )
    app.dependency_overrides[get_runner] = lambda: runner
    r = client.post(
        "/webhooks/alertmanager",
        json=FIRING,
        headers={"X-API-Key": "change-me"},
    ).json()
    inc = client.get(
        f"/incidents/{r['results'][0]['incident']}", headers={"X-API-Key": "change-me"}
    ).json()
    assert inc["tokens_total"] == 120 and inc["cost_usd"] == 0.0123


def test_hitting_the_token_budget_escalates_instead_of_failing(client, stub):
    import dataclasses

    from api.main import app
    from api.runtime import get_runner
    from core.llm import BudgetExceeded

    def over_budget(_state):
        raise BudgetExceeded("too many tokens")

    deps = dataclasses.replace(stub.deps(), reason=over_budget)
    app.dependency_overrides[get_runner] = lambda: Runner(
        build_graph(deps, MemorySaver()), SessionLocal
    )
    r = client.post(
        "/webhooks/alertmanager",
        json=FIRING,
        headers={"X-API-Key": "change-me"},
    ).json()
    inc = client.get(
        f"/incidents/{r['results'][0]['incident']}", headers={"X-API-Key": "change-me"}
    ).json()
    assert inc["status"] == "escalated"


def test_live_mode_refuses_to_run_without_an_explicit_kube_context():
    import pytest

    with pytest.raises(RuntimeError, match="KUBE_CONTEXT"):
        build_live(llm=LLM("m", completion=fake()))


def test_live_backend_uses_the_mcp_reader_when_a_url_is_configured(monkeypatch):
    import contextlib

    import core.live as live_mod
    from adapters.mcp_k8s import McpK8sReader

    seen = {}

    def spy(k8s, *args, **kwargs):
        seen["reader"] = k8s
        return lambda state: []

    monkeypatch.setattr(live_mod, "make_collect", spy)
    with contextlib.suppress(Exception):  # llm_deps needs a real LLM; only the reader matters here
        live_mod.build_live(llm=object(), mcp_url="http://127.0.0.1:1/mcp", mcp_token="t")
    assert isinstance(seen["reader"], McpK8sReader)
