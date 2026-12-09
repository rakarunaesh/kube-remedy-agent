"""drop approval columns (the agent no longer waits for approval)

Revision ID: d4e8a1b6c2f0
Revises: c3a1e5d7f9b2
Create Date: 2026-12-09 12:40:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "d4e8a1b6c2f0"
down_revision: str | Sequence[str] | None = "c3a1e5d7f9b2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.drop_column("incidents", "approval_deadline")
    op.drop_column("incidents", "proposal")


def downgrade() -> None:
    op.add_column(
        "incidents", sa.Column("proposal", postgresql.JSONB(astext_type=sa.Text()), nullable=True)
    )
    op.add_column(
        "incidents", sa.Column("approval_deadline", sa.DateTime(timezone=True), nullable=True)
    )
