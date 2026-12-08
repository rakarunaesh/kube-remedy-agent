from core.db import SessionLocal
from core.evidence_store import EvidenceStore, RawEvidence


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
