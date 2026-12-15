"""roles held in a scope only (a game, a world)

Revision ID: auth_0007
Revises: auth_0006
Created: 2026-12-15
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "auth_0007"
down_revision: str | Sequence[str] | None = "auth_0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "auth_grant",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("auth_user.id", ondelete="CASCADE"), nullable=False),
        sa.Column("role", sa.String(60), nullable=False),
        sa.Column("scope", sa.String(120), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("by", sa.Integer(), nullable=True),
    )
    op.create_index("ix_auth_grant_user", "auth_grant", ["user_id"])


def downgrade() -> None:
    op.drop_index("ix_auth_grant_user", "auth_grant")
    op.drop_table("auth_grant")
