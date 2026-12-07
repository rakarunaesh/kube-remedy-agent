"""audit log and proposal columns

Revision ID: b99ac67b4de8
Revises: 42f5129c8c4f
Create Date: 2026-11-23 16:51:24.206636

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "b99ac67b4de8"
down_revision: str | Sequence[str] | None = "42f5129c8c4f"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "audit_log",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("incident_id", sa.String(), nullable=False),
        sa.Column("seq", sa.Integer(), nullable=False),
        sa.Column("actor", sa.String(), nullable=False),
        sa.Column("event", sa.String(), nullable=False),
        sa.Column("detail", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("ts", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_audit_log_incident_id"), "audit_log", ["incident_id"], unique=False)
    op.add_column(
        "incidents", sa.Column("proposal", postgresql.JSONB(astext_type=sa.Text()), nullable=True)
    )
    op.add_column(
        "incidents", sa.Column("approval_deadline", sa.DateTime(timezone=True), nullable=True)
    )


def downgrade() -> None:
    op.drop_column("incidents", "approval_deadline")
    op.drop_column("incidents", "proposal")
    op.drop_index(op.f("ix_audit_log_incident_id"), table_name="audit_log")
    op.drop_table("audit_log")
