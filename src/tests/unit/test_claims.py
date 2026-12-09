"""verify_claims: a specific fact the model states must appear in the evidence it cites."""

from core.claims import check_claims, extract_claims
from core.rca import build_rca

EVID = [
    {
        "id": "ev-1",
        "source": "describe",
        "summary": "Image: registry.io/shop/web:v2.1.8\nLast State: Terminated Reason: OOMKilled Exit Code: 137\nLimits memory: 128Mi",
    },
    {
        "id": "ev-2",
        "source": "events",
        "summary": "Back-off restarting failed container web in pod web-7d9f6c-x2k9p",
    },
]


def state(cause, rationale="", refs=("ev-1",), params=None, conf=0.9):
    return {
        "alert": {"labels": {"namespace": "shop", "pod": "web-7d9f6c-x2k9p"}},
        "evidence": EVID,
        "causes": [
            {
                "cause": cause,
                "category": "oom_killed",
                "confidence": conf,
                "evidence_refs": list(refs),
            }
        ],
        "proposal": {
            "action": {"id": "set_resources", "params": params or {}},
            "citations": ["ev-1"],
            "rationale": rationale,
        },
    }


def test_extracts_the_checkable_facts():
    got = extract_claims(
        "Image `web:v2.9.0` exits with exit code 137 and limit 128Mi on pod web-7d9f6c-x2k9p"
    )
    assert {"web:v2.9.0", "exit code 137", "128Mi", "web-7d9f6c-x2k9p"} <= set(got)


def test_supported_facts_pass():
    s = state(
        "Container was OOMKilled with exit code 137 at a 128Mi limit",
        "Pod web-7d9f6c-x2k9p, image registry.io/shop/web:v2.1.8",
    )
    assert check_claims(s) == ([], [])


def test_a_fabricated_image_tag_or_exit_code_is_found():
    cause, rationale = check_claims(
        state(
            "Image tag v9.9.9 does not exist: `registry.io/shop/web:v9.9.9`",
            "Exit code 1 from pod web-1a2b3c",
        )
    )
    assert any("v9.9.9" in p for p in cause)
    assert any("exit code 1" in p for p in rationale) and any("web-1a2b3c" in p for p in rationale)


def test_a_value_the_model_proposes_is_not_a_claim_about_the_past():
    s = state(
        "OOMKilled at 128Mi",
        "Raise the limit from 128Mi to 512Mi",
        params={"memory_limit": "512Mi"},
    )
    assert check_claims(s) == ([], [])


def test_an_unsupported_cause_fact_makes_the_report_abstain():
    from core.graph.nodes import make_nodes
    from core.graph.stubs import StubBackend

    deps = StubBackend().deps()
    s = state("OOMKilled; the image `web:v9.9.9` is broken")
    s["verify_claims_out"] = None
    node = make_nodes(deps)["verify_claims"]
    deps.verify_claims = check_claims
    out = make_nodes(deps)["verify_claims"](s)
    assert out["unsupported_claims"] and out["causes"][0]["confidence"] <= 0.4
    merged = {**s, **out}
    rca = build_rca(merged)
    assert rca.status == "inconclusive" and "no cited evidence contains" in " ".join(rca.gaps)
    assert node  # built from the stub deps without error
