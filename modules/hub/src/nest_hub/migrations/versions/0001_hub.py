"""hub

Revision ID: hub_0001
Revises:
Created: 2026-12-26 09:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "hub_0001"
down_revision: str | Sequence[str] | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "hub_read",
        sa.Column("user_id", sa.Integer(), autoincrement=False, nullable=False),
        sa.Column("room", sa.String(length=60), nullable=False),
        sa.Column("last_read", sa.Integer(), nullable=False),
        sa.PrimaryKeyConstraint("user_id", "room", name=op.f("pk_hub_read")),
    )


def downgrade() -> None:
    op.drop_table("hub_read")
