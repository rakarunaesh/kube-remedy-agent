"""Structured RCA: derived by code, abstains when the evidence does not support an answer."""

import typing

import pytest

from core.llm_schemas import Category
from core.rca import ABSTAIN_CATEGORIES, VERIFY, build_rca

EV = [
    {"id": "ev-1", "source": "pod", "summary": "OOMKilled", "error": False},
    {"id": "ev-2", "source": "events", "summary": "BackOff", "error": False},
    {"id": "ev-3", "source": "top", "summary": "collector 'top' failed", "error": True},
]
ALERT = {"labels": {"namespace": "shop", "pod": "cart-1", "deployment": "cart"}}


def state(cause=None, **kw):
    base = {"category": "oom_killed", "cause": "memory limit", "confidence": 0.9}
    base["evidence_refs"] = ["ev-1", "ev-2"]
    if cause:
        base.update(cause)
    return {
        "alert": ALERT,
        "evidence": EV,
        "causes": [base],
        "proposal": {"action": {"id": "rollout_restart", "risk": "low"}},
        **kw,
    }


def test_two_independent_sources_no_conflicts_is_high_confidence():
    r = build_rca(state())
    assert (r.status, r.confidence, r.root_cause_code) == ("diagnosed", "high", "oom_killed")
    assert r.evidence_ids == ["ev-1", "ev-2"]
    assert r.recommended_action == "rollout_restart" and r.risk == "low"
    assert r.affected_resources == ["pod/shop/cart-1", "deployment/shop/cart"]
    assert r.verification_steps


def test_single_source_is_medium_and_conflict_or_failed_source_is_low():
    assert build_rca(state({"evidence_refs": ["ev-1"]})).confidence == "medium"
    assert build_rca(state({"conflicts": ["ev-2"]})).confidence == "low"
    low = build_rca(state({"evidence_refs": ["ev-1", "ev-3"]}))
    assert low.confidence == "low" and "ev-3 failed" in low.gaps


def test_model_confidence_number_does_not_raise_the_category():
    r = build_rca(state({"confidence": 0.99, "evidence_refs": ["ev-1"]}))
    assert r.confidence == "medium"  # not "high": only checkable signals count


@pytest.mark.parametrize(
    "cause, why",
    [
        ({"category": "unknown"}, "could not tie"),
        ({"confidence": 0.2}, "below threshold"),
        ({"evidence_refs": ["ev-9"]}, "does not exist"),
        ({"evidence_refs": ["ev-3"]}, "every cited source failed"),
    ],
)
def test_abstains_instead_of_guessing(cause, why):
    r = build_rca(state(cause))
    assert r.status == "inconclusive" and r.confidence == "low"
    assert why in " ".join(r.gaps)
    assert r.recommended_action == "no_action"


def test_no_causes_abstains_and_healthy_is_no_fault_not_a_fault():
    assert build_rca({"alert": ALERT, "evidence": EV, "causes": []}).status == "inconclusive"
    r = build_rca(state({"category": "no_fault", "cause": "healthy"}))
    assert r.status == "no_fault" and r.recommended_action == "no_action"


def test_every_fault_category_has_verification_steps():
    cats = set(typing.get_args(Category)) - ABSTAIN_CATEGORIES - {"no_fault"}
    assert cats == set(VERIFY)
