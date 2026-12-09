"""episodes become past investigations (workload, command, facts, alert_cleared)

Revision ID: e5f9b2c7d1a3
Revises: d4e8a1b6c2f0
Create Date: 2026-12-09 15:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "e5f9b2c7d1a3"
down_revision: str | Sequence[str] | None = "d4e8a1b6c2f0"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("episodes", sa.Column("namespace", sa.String(), nullable=True))
    op.add_column("episodes", sa.Column("workload", sa.String(), nullable=True))
    op.add_column("episodes", sa.Column("command", sa.String(), nullable=True))
    op.add_column(
        "episodes", sa.Column("facts", postgresql.JSONB(astext_type=sa.Text()), nullable=True)
    )
    op.add_column("episodes", sa.Column("signature", sa.String(), nullable=True))
    op.add_column(
        "episodes",
        sa.Column("alert_cleared", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    op.create_index("ix_episodes_workload", "episodes", ["workload"])
    # Rows from the old design claimed a verified fix; nothing is verified now, so say so.
    op.execute("UPDATE episodes SET outcome = 'recommended' WHERE outcome = 'verified'")


def downgrade() -> None:
    op.drop_index("ix_episodes_workload", table_name="episodes")
    for col in ("alert_cleared", "signature", "facts", "command", "workload", "namespace"):
        op.drop_column("episodes", col)
