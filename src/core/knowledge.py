"""Knowledge base (markdown runbooks) and memory (past verified incidents) for the retrieve step.

Both are reference material for the model, never instructions: they are wrapped as <runbook> data,
cited by id, and the answer must still be grounded in live evidence (grounding requires at least
one live evidence id). Selection is by code (root-cause category), not by embeddings.
"""

import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import yaml
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from core.models import Episode

RUNBOOK_DIR = Path(__file__).parent.parent / "runbooks"
MAX_RUNBOOKS = 2
MAX_RUNBOOK_CHARS = 1500
MAX_EPISODES = 2
MEMORY_MAX_AGE = timedelta(days=90)
_FRONT = re.compile(r"\A---\n(.*?)\n---\n(.*)\Z", re.DOTALL)


@dataclass(frozen=True)
class Runbook:
    file: str
    title: str
    categories: tuple[str, ...]
    body: str


def load_runbooks(directory: Path = RUNBOOK_DIR) -> dict[str, Runbook]:
    books: dict[str, Runbook] = {}
    for f in sorted(directory.glob("*.md")):
        m = _FRONT.match(f.read_text())
        if not m:
            raise ValueError(f"{f.name}: missing front matter (title, categories)")
        meta = yaml.safe_load(m.group(1)) or {}
        books[f.name] = Runbook(
            f.name, meta["title"], tuple(meta.get("categories") or ()), m.group(2).strip()
        )
    return books


def _top_categories(state: dict[str, Any]) -> list[str]:
    out: list[str] = []
    for c in state.get("causes", []):
        cat = c.get("category")
        if cat and cat not in ("unknown", "no_fault") and cat not in out:
            out.append(cat)
    return out[:2]


def select_runbooks(
    state: dict[str, Any], books: dict[str, Runbook], playbook_runbook: str | None = None
) -> list[Runbook]:
    picked: list[Runbook] = []
    for cat in _top_categories(state):
        for b in books.values():
            if cat in b.categories and b not in picked:
                picked.append(b)
    if not picked and playbook_runbook in books:  # fall back to the triage playbook's runbook
        picked.append(books[playbook_runbook])
    return picked[:MAX_RUNBOOKS]


class MemoryStore:
    def __init__(self, session_factory: Callable[[], Session]) -> None:
        self._sf = session_factory

    def record(self, state: dict[str, Any]) -> bool:
        """Store an episode only for a resolved incident whose fix was verified healthy."""
        if state.get("status") != "resolved" or not (state.get("verification") or {}).get(
            "healthy"
        ):
            return False
        causes = state.get("causes") or []
        if not causes:
            return False
        labels = (state.get("alert") or {}).get("labels", {})
        action = ((state.get("proposal") or {}).get("action") or {}).get("id")
        with self._sf() as db:
            if db.scalar(select(Episode).where(Episode.incident_id == state["incident_id"])):
                return False
            db.add(
                Episode(
                    incident_id=state["incident_id"],
                    tenant_id=state.get("tenant_id", "default"),
                    alertname=labels.get("alertname"),
                    workload_kind=labels.get("workload_kind"),
                    root_cause=causes[0]["category"],
                    summary=str(causes[0]["cause"])[:300],
                    fix_action=action,
                    outcome="verified",
                )
            )
            db.commit()
        return True

    def purge(self, older_than_days: int | None = None, incident_id: str | None = None) -> int:
        """Delete episodes: those older than N days, and/or one incident's (e.g. one that should not have been kept).

        Returns the number of rows deleted. At least one filter is required, so a bare call cannot wipe the table.
        """
        if older_than_days is None and incident_id is None:
            raise ValueError("give older_than_days and/or incident_id")
        stmt = delete(Episode)
        if older_than_days is not None:
            if older_than_days < 0:
                raise ValueError("older_than_days must be >= 0")
            stmt = stmt.where(
                Episode.created_at < datetime.now(UTC) - timedelta(days=older_than_days)
            )
        if incident_id is not None:
            stmt = stmt.where(Episode.incident_id == incident_id)
        with self._sf() as db:
            n = db.execute(stmt).rowcount  # type: ignore[attr-defined]
            db.commit()
        return int(n or 0)

    def recall(
        self, alertname: str | None, categories: list[str], tenant_id: str = "default"
    ) -> list[Episode]:
        if not categories and not alertname:
            return []
        cutoff = datetime.now(UTC) - MEMORY_MAX_AGE
        with self._sf() as db:
            rows = db.scalars(
                select(Episode)
                .where(
                    Episode.tenant_id == tenant_id,
                    Episode.outcome == "verified",
                    Episode.created_at >= cutoff,
                    Episode.root_cause.in_(categories)
                    if categories
                    else Episode.alertname == alertname,
                )
                .order_by(Episode.created_at.desc())
                .limit(MAX_EPISODES)
            ).all()
            db.expunge_all()
        return list(rows)


def make_retrieve(
    books: dict[str, Runbook] | None = None,
    memory: MemoryStore | None = None,
    playbook_runbooks: dict[str, str | None] | None = None,
) -> Callable[[dict[str, Any]], list[dict[str, Any]]]:
    books = load_runbooks() if books is None else books

    def retrieve(state: dict[str, Any]) -> list[dict[str, Any]]:
        chunks: list[dict[str, Any]] = []
        pb = (playbook_runbooks or {}).get(state.get("playbook") or "")
        for b in select_runbooks(state, books, pb):
            chunks.append(
                {"id": f"rb:{b.file}", "text": f"{b.title}\n{b.body}"[:MAX_RUNBOOK_CHARS]}
            )
        if memory is not None:
            labels = (state.get("alert") or {}).get("labels", {})
            for e in memory.recall(
                labels.get("alertname"), _top_categories(state), state.get("tenant_id", "default")
            ):
                chunks.append(
                    {
                        "id": f"mem:{e.incident_id}",
                        "text": (
                            "PAST INCIDENT (a hint only; it may be outdated or not apply; "
                            f"confirm with live evidence). Root cause {e.root_cause}: {e.summary}. "
                            f"Fix that worked: {e.fix_action or 'none recorded'}."
                        ),
                    }
                )
        return chunks

    return retrieve
