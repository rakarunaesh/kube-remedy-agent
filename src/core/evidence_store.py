"""Persist redacted raw evidence per incident, and load it back for replay."""

from collections.abc import Callable
from dataclasses import dataclass

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from core.models import EvidenceRecord

MAX_STORED_CHARS = 200_000


@dataclass
class RawEvidence:
    id: str
    source: str
    kind: str
    content: str
    error: bool = False


class EvidenceStore:
    def __init__(self, session_factory: Callable[[], Session]) -> None:
        self.session_factory = session_factory

    def save(self, incident_id: str, attempt: int, items: list[RawEvidence]) -> None:
        self._write(incident_id, attempt, items, replace=True)

    def append(self, incident_id: str, attempt: int, items: list[RawEvidence]) -> None:
        """Add follow-up evidence to an attempt (diagnostic loop) without replacing what is there."""
        self._write(incident_id, attempt, items, replace=False)

    def _write(
        self, incident_id: str, attempt: int, items: list[RawEvidence], replace: bool
    ) -> None:
        with self.session_factory() as db:
            # a re-run of the same attempt replaces its evidence instead of duplicating it
            if replace:
                db.execute(
                    delete(EvidenceRecord).where(
                        EvidenceRecord.incident_id == incident_id,
                        EvidenceRecord.attempt == attempt,
                    )
                )
            for it in items:
                db.add(
                    EvidenceRecord(
                        incident_id=incident_id,
                        attempt=attempt,
                        evidence_id=it.id,
                        source=it.source,
                        kind=it.kind,
                        content=it.content[:MAX_STORED_CHARS],
                        error=it.error,
                    )
                )
            db.commit()

    def load(self, incident_id: str, attempt: int | None = None) -> list[RawEvidence]:
        """Evidence for one attempt (default: the latest)."""
        with self.session_factory() as db:
            if attempt is None:
                attempt = db.scalar(
                    select(func.max(EvidenceRecord.attempt)).where(
                        EvidenceRecord.incident_id == incident_id
                    )
                )
            if attempt is None:
                return []
            rows = db.scalars(
                select(EvidenceRecord)
                .where(EvidenceRecord.incident_id == incident_id, EvidenceRecord.attempt == attempt)
                .order_by(EvidenceRecord.id)
            )
            return [RawEvidence(r.evidence_id, r.source, r.kind, r.content, r.error) for r in rows]
