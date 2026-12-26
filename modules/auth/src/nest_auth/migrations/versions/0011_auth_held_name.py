"""the names held after two accounts of one person are made one

Revision ID: auth_0011
Revises: auth_0010
Created: 2026-12-26
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "auth_0011"
down_revision: str | Sequence[str] | None = "auth_0010"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "auth_held_name",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("auth_user.id", ondelete="CASCADE"), nullable=False),
        sa.Column("until", sa.DateTime(), nullable=False),
    )
    op.create_index("ix_auth_held_name_user_id", "auth_held_name", ["user_id"])


def downgrade() -> None:
    op.drop_index("ix_auth_held_name_user_id", table_name="auth_held_name")
    op.drop_table("auth_held_name")
