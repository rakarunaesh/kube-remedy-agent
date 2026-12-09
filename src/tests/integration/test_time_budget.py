"""An investigation that outlives its wall-clock budget ends `failed` with a reason, never hangs."""

import dataclasses
import time

from langgraph.checkpoint.memory import MemorySaver
from sqlalchemy import select

from core.db import SessionLocal
from core.graph.build import build_graph
from core.graph.stubs import StubBackend
from core.models import AuditLog, Incident
from core.runner import Runner


def test_a_slow_step_ends_the_run_failed_and_says_why(client):
    deps = dataclasses.replace(
        StubBackend().deps(), reason=lambda s: (time.sleep(0.3), StubBackend().deps().reason(s))[1]
    )
    runner = Runner(build_graph(deps, MemorySaver()), SessionLocal, time_limit_seconds=0.1)
    with SessionLocal() as db:
        db.add(
            Incident(
                id="inc-9001",
                fingerprint="f",
                alert={"labels": {"alertname": "X", "namespace": "demo", "pod": "p"}},
            )
        )
        db.commit()
    runner.start("inc-9001")
    with SessionLocal() as db:
        assert db.get(Incident, "inc-9001").status == "failed"
        events = [
            a.event for a in db.scalars(select(AuditLog).where(AuditLog.incident_id == "inc-9001"))
        ]
    assert "budget_exceeded" in events


def test_no_limit_means_the_run_finishes(client):
    runner = Runner(
        build_graph(StubBackend().deps(), MemorySaver()), SessionLocal, time_limit_seconds=0
    )
    with SessionLocal() as db:
        db.add(
            Incident(
                id="inc-9002",
                fingerprint="g",
                alert={"labels": {"alertname": "X", "namespace": "demo", "pod": "oom-app"}},
            )
        )
        db.commit()
    runner.start("inc-9002")
    with SessionLocal() as db:
        assert db.get(Incident, "inc-9002").status == "rca_only"
