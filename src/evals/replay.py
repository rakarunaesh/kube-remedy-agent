"""Re-run reasoning on the evidence saved for a real incident (no cluster needed).

    PYTHONPATH=src uv run python -m evals.replay inc-0007 --backend baseline|llm

Use it to test a prompt, model or cap change against something that really happened.
"""

import argparse
import json
from typing import Any

from langgraph.checkpoint.memory import MemorySaver

from core.db import SessionLocal
from core.evidence import build_evidence
from core.evidence_store import EvidenceStore
from core.graph.build import build_graph, initial_state
from core.models import Incident
from evals.backends import BACKEND_NAMES, get_backend


def replay(
    incident_id: str, backend_name: str = "baseline", attempt: int | None = None
) -> dict[str, Any]:
    raw = EvidenceStore(SessionLocal).load(incident_id, attempt)
    if not raw:
        raise LookupError(f"no saved evidence for {incident_id}")
    with SessionLocal() as db:
        inc = db.get(Incident, incident_id)
        if inc is None:
            raise LookupError(f"unknown incident {incident_id}")
        alert = inc.alert
    # rebuilt from raw with the CURRENT caps, so cap changes can be tested too
    evidence = [build_evidence(r.id, r.source, r.kind, r.content, error=r.error)[0] for r in raw]
    backend = get_backend(backend_name)
    tid = f"replay-{incident_id}"
    graph = build_graph(backend.make_deps(evidence), MemorySaver())
    state = graph.invoke(initial_state(tid, alert), {"configurable": {"thread_id": tid}})
    usage = backend.usage(tid)
    return {
        "causes": state.get("causes"),
        "proposal": state.get("proposal"),
        "policy": state.get("policy"),
        "status": state.get("status"),
        "tokens": usage.total_tokens,
        "cost_usd": usage.cost_usd,
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("incident_id")
    ap.add_argument("--backend", choices=BACKEND_NAMES, default="baseline")
    ap.add_argument("--attempt", type=int)
    a = ap.parse_args()
    print(json.dumps(replay(a.incident_id, a.backend, a.attempt), indent=2, default=str))


if __name__ == "__main__":
    main()
