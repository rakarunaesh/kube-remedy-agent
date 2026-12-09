"""Operator tool for the episode memory: list what is stored, purge by age or by incident.

    PYTHONPATH=src uv run python -m core.memory_admin --list
    PYTHONPATH=src uv run python -m core.memory_admin --purge-older-than 180
    PYTHONPATH=src uv run python -m core.memory_admin --purge-incident inc-0007

Talks to the database directly (DATABASE_URL), so it is for whoever already has database access; it is not exposed
through the agent API.
"""

import argparse
import sys

from sqlalchemy import select

from core.db import SessionLocal
from core.knowledge import MemoryStore
from core.models import Episode


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("--list", action="store_true")
    ap.add_argument("--purge-older-than", type=int, metavar="DAYS")
    ap.add_argument("--purge-incident", metavar="INCIDENT_ID")
    args = ap.parse_args(argv)
    if not (args.list or args.purge_older_than is not None or args.purge_incident):
        ap.error("give --list, --purge-older-than or --purge-incident")
    if args.list:
        with SessionLocal() as db:
            rows = db.scalars(select(Episode).order_by(Episode.created_at.desc())).all()
        for e in rows:
            print(
                f"{e.incident_id}  {e.created_at:%Y-%m-%d}  {e.root_cause:<28} {e.workload or '-':<20} "
                f"{e.fix_action or '-'}{'  (alert cleared)' if e.alert_cleared else ''}"
            )
        print(f"{len(rows)} episode(s)")
    if args.purge_older_than is not None or args.purge_incident:
        n = MemoryStore(SessionLocal).purge(args.purge_older_than, args.purge_incident)
        print(f"deleted {n} episode(s)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
