"""Episode memory in Postgres: verified outcomes only, hints labelled, stale and unverified excluded."""

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import text, update

from core.db import SessionLocal, engine
from core.knowledge import MemoryStore, load_runbooks, make_retrieve
from core.models import Episode


@pytest.fixture
def mem():
    with engine.begin() as c:
        c.execute(text("TRUNCATE episodes"))
    return MemoryStore(SessionLocal)


def resolved(incident_id="inc-1", healthy=True, status="resolved", cat="service_selector_mismatch"):
    return {
        "incident_id": incident_id,
        "status": status,
        "verification": {"healthy": healthy},
        "causes": [{"cause": "selector app=wbe does not match pods", "category": cat}],
        "proposal": {"action": {"id": "patch_service_selector"}},
        "alert": {"labels": {"alertname": "ServiceNoEndpoints"}},
    }


def test_only_verified_resolved_incidents_are_recorded(mem):
    assert not mem.record(resolved(healthy=False))
    assert not mem.record(resolved(status="escalated"))
    assert mem.record(resolved())
    assert not mem.record(resolved())  # same incident twice
    assert len(mem.recall("ServiceNoEndpoints", ["service_selector_mismatch"])) == 1


def test_recall_matches_category_ignores_others_and_stale(mem):
    mem.record(resolved("inc-1"))
    mem.record(resolved("inc-2", cat="oom_killed"))
    assert [e.incident_id for e in mem.recall(None, ["service_selector_mismatch"])] == ["inc-1"]
    assert mem.recall(None, ["image_pull"]) == []
    with SessionLocal() as db:
        db.execute(update(Episode).values(created_at=datetime.now(UTC) - timedelta(days=200)))
        db.commit()
    assert mem.recall(None, ["service_selector_mismatch"]) == []


def test_repeat_incident_gets_a_labelled_hint_and_a_new_kind_does_not(mem):
    mem.record(resolved("inc-1"))
    retrieve = make_retrieve(load_runbooks(), mem)
    base = {"alert": {"labels": {"alertname": "ServiceNoEndpoints"}}}
    hit = retrieve({**base, "causes": [{"category": "service_selector_mismatch", "cause": "x"}]})
    memo = next(c for c in hit if c["id"].startswith("mem:"))
    assert "hint only" in memo["text"] and "confirm with live evidence" in memo["text"]
    miss = retrieve({**base, "causes": [{"category": "oom_killed", "cause": "x"}]})
    assert not any(c["id"].startswith("mem:") for c in miss)


def test_purge_by_age_by_incident_and_never_without_a_filter(mem):
    for i in ("inc-1", "inc-2", "inc-3"):
        mem.record(resolved(i))
    with SessionLocal() as db:
        db.execute(
            update(Episode)
            .where(Episode.incident_id == "inc-1")
            .values(created_at=datetime.now(UTC) - timedelta(days=200))
        )
        db.commit()
    with pytest.raises(ValueError):
        mem.purge()  # a bare call must not wipe everything
    assert mem.purge(older_than_days=180) == 1  # only inc-1 is that old
    assert mem.purge(incident_id="inc-2") == 1  # e.g. an episode that should not have been kept
    with SessionLocal() as db:
        left = [e.incident_id for e in db.query(Episode).all()]
    assert left == ["inc-3"]
    assert mem.purge(incident_id="inc-missing") == 0


def test_memory_admin_lists_and_purges(mem, capsys):
    from core.memory_admin import main

    mem.record(resolved("inc-9"))
    assert main(["--list"]) == 0 and "inc-9" in capsys.readouterr().out
    assert main(["--purge-incident", "inc-9"]) == 0 and "deleted 1" in capsys.readouterr().out
    with pytest.raises(SystemExit):
        main([])  # needs an action
