from datetime import datetime

from sqlalchemy import Boolean, DateTime, Float, Index, Integer, String, Text, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    pass


class Incident(Base):
    __tablename__ = "incidents"

    id: Mapped[str] = mapped_column(String, primary_key=True)  # inc-0001
    tenant_id: Mapped[str] = mapped_column(String, nullable=False, default="default")
    fingerprint: Mapped[str] = mapped_column(String, nullable=False)
    alert: Mapped[dict] = mapped_column(JSONB, nullable=False)
    cluster: Mapped[str | None] = mapped_column(String)
    namespace: Mapped[str | None] = mapped_column(String)
    service: Mapped[str | None] = mapped_column(String)
    playbook: Mapped[str | None] = mapped_column(String)
    # open | running | rca_only | resolved | escalated | failed
    status: Mapped[str] = mapped_column(String, nullable=False, default="open")
    severity: Mapped[str | None] = mapped_column(String)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    tokens_total: Mapped[int | None] = mapped_column(Integer)  # LLM tokens used by this incident
    cost_usd: Mapped[float | None] = mapped_column(Float)

    __table_args__ = (
        Index("ix_incidents_tenant_fp_created", "tenant_id", "fingerprint", "created_at"),
    )


class AuditLog(Base):
    """Append-only record of what the agent, code and humans did on an incident."""

    __tablename__ = "audit_log"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    incident_id: Mapped[str] = mapped_column(String, nullable=False, index=True)
    seq: Mapped[int] = mapped_column(Integer, nullable=False)
    actor: Mapped[str] = mapped_column(String, nullable=False)
    event: Mapped[str] = mapped_column(String, nullable=False)
    detail: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    ts: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class EvidenceRecord(Base):
    """Raw (redacted, uncapped) evidence per incident, so a run can be replayed offline."""

    __tablename__ = "evidence"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    incident_id: Mapped[str] = mapped_column(String, nullable=False, index=True)
    attempt: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    evidence_id: Mapped[str] = mapped_column(String, nullable=False)
    source: Mapped[str] = mapped_column(String, nullable=False)
    kind: Mapped[str] = mapped_column(String, nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    error: Mapped[bool] = mapped_column(nullable=False, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Episode(Base):
    """One completed investigation, kept as a hint for future ones. Unconfirmed by design; no raw logs."""

    __tablename__ = "episodes"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    incident_id: Mapped[str] = mapped_column(String, nullable=False, unique=True)
    tenant_id: Mapped[str] = mapped_column(String, nullable=False, default="default")
    alertname: Mapped[str | None] = mapped_column(String, index=True)
    workload_kind: Mapped[str | None] = mapped_column(String)
    root_cause: Mapped[str] = mapped_column(String, nullable=False, index=True)  # category code
    summary: Mapped[str] = mapped_column(String, nullable=False)  # one short sentence
    fix_action: Mapped[str | None] = mapped_column(String)
    outcome: Mapped[str] = mapped_column(
        String, nullable=False
    )  # recommended (nothing is verified)
    namespace: Mapped[str | None] = mapped_column(String)
    workload: Mapped[str | None] = mapped_column(String, index=True)
    command: Mapped[str | None] = mapped_column(String)  # the kubectl text that was recommended
    facts: Mapped[list | None] = mapped_column(
        JSONB
    )  # up to 3 short redacted facts (tag, exit code)
    signature: Mapped[str | None] = mapped_column(String)
    alert_cleared: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
