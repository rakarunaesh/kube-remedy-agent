from core.db import SessionLocal
from core.evidence import build_evidence, cap_text, estimate_tokens, redact
from core.evidence_store import EvidenceStore, RawEvidence


def test_redacts_secrets_of_every_kind():
    text = "\n".join(  # noqa: FLY002
        [
            "DB_PASSWORD=hunter2",
            "api_key: 'sk-live-abcdef123456'",
            "Authorization: Bearer abcdefghijklmnop1234",
            "aws AKIAABCDEFGHIJKLMNOP",
            "jwt eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.abcdefghijklmnop",
            "contact alice@example.com",
            "-----BEGIN RSA PRIVATE KEY-----\nMIIBOgIBAAJB\n-----END RSA PRIVATE KEY-----",
        ]
    )
    clean, n = redact(text)
    for leaked in (
        "hunter2",
        "sk-live",
        "abcdefghijklmnop1234",
        "AKIAABCDEFGHIJKLMNOP",
        "eyJhbGci",
        "alice@example.com",
        "MIIBOgIBAAJB",
    ):
        assert leaked not in clean
    assert n >= 7


def test_redaction_keeps_diagnostic_text_intact():
    keep = [
        "KeyError: 'DATABASE_URL'",
        'Error: secret "db-creds" not found',
        "exit code 137, OOMKilled=true",
        "Back-off pulling image app@sha256:0123456789abcdef",
        "pod 10.0.3.14 not ready",
    ]
    for line in keep:
        assert redact(line) == (line, 0)


def test_cap_keeps_the_right_end():
    lines = [f"line {i}" for i in range(5000)]
    text = "\n".join(lines)
    tail, cut = cap_text(text, 200, "tail")
    assert cut and "line 4999" in tail and "line 0\n" not in tail and "truncated" in tail
    head, _ = cap_text(text, 200, "head")
    assert "line 0" in head and "line 4999" not in head
    both, _ = cap_text(text, 200, "head_tail")
    assert "line 0" in both and "line 4999" in both and "truncated" in both
    assert estimate_tokens(tail) < 260


def test_small_text_is_untouched():
    assert cap_text("short", 100, "tail") == ("short", False)


def test_build_evidence_redacts_before_capping_and_returns_clean_raw():
    raw = "PASSWORD=hunter2\n" + "x\n" * 10_000
    ev, clean = build_evidence("ev-1", "previous_logs", "logs", raw)
    assert "hunter2" not in ev["summary"] and "hunter2" not in clean
    assert ev["truncated"] and ev["redactions"] == 1 and ev["tokens_est"] < 900
    assert len(clean) > len(ev["summary"])  # raw kept uncapped for replay


def test_store_roundtrip_latest_attempt_and_overwrite(client):
    store = EvidenceStore(SessionLocal)
    store.save("inc-t", 0, [RawEvidence("ev-1", "pod", "pod", "a")])
    store.save(
        "inc-t",
        1,
        [
            RawEvidence("ev-1", "pod", "pod", "b"),
            RawEvidence("ev-2", "events", "events", "c", True),
        ],
    )
    assert [e.content for e in store.load("inc-t")] == ["b", "c"]  # latest attempt
    assert [e.content for e in store.load("inc-t", 0)] == ["a"]
    store.save("inc-t", 1, [RawEvidence("ev-1", "pod", "pod", "z")])  # same attempt replaces
    assert [e.content for e in store.load("inc-t", 1)] == ["z"]
    assert store.load("nope") == []
