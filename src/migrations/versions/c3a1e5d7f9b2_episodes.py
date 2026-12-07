"""episodes table (incident memory)

Revision ID: c3a1e5d7f9b2
Revises: 34862990c969
Create Date: 2026-12-03 10:00:00

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "c3a1e5d7f9b2"
down_revision: str | Sequence[str] | None = "34862990c969"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "episodes",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("incident_id", sa.String(), nullable=False),
        sa.Column("tenant_id", sa.String(), nullable=False),
        sa.Column("alertname", sa.String(), nullable=True),
        sa.Column("workload_kind", sa.String(), nullable=True),
        sa.Column("root_cause", sa.String(), nullable=False),
        sa.Column("summary", sa.String(), nullable=False),
        sa.Column("fix_action", sa.String(), nullable=True),
        sa.Column("outcome", sa.String(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("incident_id"),
    )
    op.create_index("ix_episodes_alertname", "episodes", ["alertname"])
    op.create_index("ix_episodes_root_cause", "episodes", ["root_cause"])


def downgrade() -> None:
    op.drop_index("ix_episodes_root_cause", table_name="episodes")
    op.drop_index("ix_episodes_alertname", table_name="episodes")
    op.drop_table("episodes")
