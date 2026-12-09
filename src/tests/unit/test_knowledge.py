"""Runbook selection and grounding rules for hints (runbooks and memory)."""

import pytest

from core.grounding import check_grounding
from core.knowledge import load_runbooks, make_retrieve, select_runbooks

pytestmark = pytest.mark.unit
BOOKS = load_runbooks()


def state(*cats):
    return {"causes": [{"cause": "x", "category": c, "evidence_refs": ["ev-1"]} for c in cats]}


def test_every_runbook_parses_and_core_categories_have_one():
    assert len(BOOKS) >= 12
    covered = {c for b in BOOKS.values() for c in b.categories}
    for cat in (
        "oom_killed",
        "crashloop_app_error",
        "missing_env_var",
        "image_pull",
        "probe_failure",
        "unschedulable",
        "service_selector_mismatch",
        "service_port_mismatch",
        "pvc_provisioning_failed",
        "missing_config_volume",
        "admission_denied",
        "quota_exceeded",
    ):
        assert cat in covered, cat
    assert all(len(b.body) < 1500 for b in BOOKS.values())  # short enough to put in a prompt


def test_selects_by_cause_category_and_caps_at_two():
    assert [b.file for b in select_runbooks(state("oom_killed"), BOOKS)] == ["oom.md"]
    assert len(select_runbooks(state("oom_killed", "image_pull", "probe_failure"), BOOKS)) == 2
    assert select_runbooks(state("no_fault"), BOOKS) == []
    assert select_runbooks(state("unknown"), BOOKS) == []


def test_falls_back_to_the_playbook_runbook():
    assert [b.file for b in select_runbooks(state("unknown"), BOOKS, "crashloop.md")] == [
        "crashloop.md"
    ]


def test_retrieve_returns_citable_chunks():
    chunks = make_retrieve(BOOKS)({**state("oom_killed"), "playbook": "oom"})
    assert chunks[0]["id"] == "rb:oom.md" and "OOMKilled" in chunks[0]["text"]


def test_a_proposal_resting_only_on_a_runbook_or_memory_is_refused():
    s = {
        "evidence": [{"id": "ev-1", "source": "k8s", "summary": "deployment web restarts"}],
        "citations": [{"id": "mem:inc-1", "text": "past"}, {"id": "rb:oom.md", "text": "rb"}],
        "causes": [{"cause": "x", "category": "dependency_down", "evidence_refs": ["ev-1"]}],
        "alert": {"labels": {"namespace": "n", "pod": "web-1"}},
        "proposal": {
            "action": {
                "id": "rollout_restart",
                "params": {"namespace": "n", "deployment": "web"},
            },
            "citations": ["mem:inc-1", "rb:oom.md"],
        },
    }
    assert any("no live evidence" in p for p in check_grounding(s))
    s["proposal"]["citations"].append("ev-1")
    assert check_grounding(s) == []
