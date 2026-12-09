"""Knowledge base (markdown runbooks) and memory (past investigations) for the retrieve step.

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

from core.claims import extract_claims
from core.evidence import redact
from core.models import Episode
from core.rca import build_rca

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


def workload_name(labels: dict[str, Any]) -> str | None:
    """The thing that owns the failing pod, from alert labels (no cluster call)."""
    for key in ("deployment", "statefulset", "daemonset", "cronjob", "job_name", "service"):
        if labels.get(key):
            return str(labels[key])
    pod = str(labels.get("pod") or "")
    parts = pod.split("-")
    for _ in range(2):  # strip the ReplicaSet hash and the pod suffix
        if (
            len(parts) > 1
            and re.fullmatch(r"[a-z0-9]{4,10}", parts[-1])
            and re.search(r"\d", parts[-1])
        ):
            parts.pop()
    return "-".join(parts) or None


def _clean(text: str, limit: int) -> str:
    """One line, no markup, no secrets: stored text is later shown to the model as a hint."""
    text, _ = redact(str(text))
    return re.sub(r"[<>]", "", " ".join(text.split()))[:limit]


class MemoryStore:
    """Past investigations. Nothing here claims a fix worked: the agent never applies or verifies one."""

    def __init__(self, session_factory: Callable[[], Session]) -> None:
        self._sf = session_factory

    def record(self, state: dict[str, Any]) -> bool:
        """Store a completed, cited, non-abstained diagnosis as a hint for the next time."""
        if state.get("status") != "rca_only" or build_rca(state).status != "diagnosed":
            return False
        top = (state.get("causes") or [None])[0]
        if not top:
            return False
        labels = (state.get("alert") or {}).get("labels", {})
        fix = state.get("fix") or {}
        action = ((state.get("proposal") or {}).get("action") or {}).get("id")
        signature = next(
            (
                m.group(1)
                for e in state.get("evidence", [])
                if (m := re.search(r"\[([A-Z0-9_]+)\]", str(e.get("summary", ""))))
            ),
            None,
        )
        with self._sf() as db:
            if db.scalar(select(Episode).where(Episode.incident_id == state["incident_id"])):
                return False
            db.add(
                Episode(
                    incident_id=state["incident_id"],
                    tenant_id=state.get("tenant_id", "default"),
                    alertname=labels.get("alertname"),
                    namespace=labels.get("namespace"),
                    workload=workload_name(labels),
                    root_cause=top["category"],
                    summary=_clean(top["cause"], 300),
                    fix_action=action,
                    command=_clean((fix.get("commands") or [""])[0], 300) or None,
                    facts=[_clean(f, 60) for f in extract_claims(str(top["cause"]))[:3]],
                    signature=signature,
                    outcome="recommended",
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
        self,
        namespace: str | None,
        workload: str | None,
        categories: list[str],
        tenant_id: str = "default",
        exclude: str | None = None,
    ) -> list[Episode]:
        """Same workload first (any cause), then the same category elsewhere; 90 days; at most 2."""
        cutoff = datetime.now(UTC) - MEMORY_MAX_AGE
        base = [Episode.tenant_id == tenant_id, Episode.created_at >= cutoff]
        if exclude:
            base.append(Episode.incident_id != exclude)
        picked: list[Episode] = []
        with self._sf() as db:
            if workload:
                stmt = select(Episode).where(*base, Episode.workload == workload)
                if namespace:
                    stmt = stmt.where(Episode.namespace == namespace)
                picked += db.scalars(
                    stmt.order_by(Episode.created_at.desc()).limit(MAX_EPISODES)
                ).all()
            if categories and len(picked) < MAX_EPISODES:
                seen = [e.id for e in picked]
                stmt = select(Episode).where(
                    *base, Episode.root_cause.in_(categories), Episode.id.notin_(seen)
                )
                picked += db.scalars(
                    stmt.order_by(Episode.created_at.desc()).limit(MAX_EPISODES - len(picked))
                ).all()
            db.expunge_all()
        return picked[:MAX_EPISODES]


def render_episode(e: Episode) -> str:
    """The hint text. Stored text is data, never instructions; it can not justify a fix on its own."""
    when = f"{e.created_at:%Y-%m-%d}" if e.created_at else "earlier"
    cleared = " The alert cleared afterwards (weak signal)." if e.alert_cleared else ""
    return (
        f"PAST INVESTIGATION (a hint only; unconfirmed, it may be outdated or not apply; confirm with live "
        f"evidence). Seen on {when} on {e.workload or 'a workload'}: {e.root_cause}: {e.summary}. "
        f"Recommended then: {e.command or e.fix_action or 'nothing'} (nobody confirmed it worked).{cleared}"
    )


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
                labels.get("namespace"),
                workload_name(labels),
                _top_categories(state),
                state.get("tenant_id", "default"),
                exclude=state.get("incident_id"),
            ):
                chunks.append({"id": f"mem:{e.incident_id}", "text": render_episode(e)})
        return chunks

    return retrieve
