"""a timed mute that holds in a part of the site alone

Revision ID: chat_0003
Revises: chat_0002
Created: 2026-12-26
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "chat_0003"
down_revision: str | Sequence[str] | None = "chat_0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "chat_mute_in",
        sa.Column("scope", sa.String(length=120), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("until", sa.DateTime(), nullable=False),
        sa.Column("by_user_id", sa.Integer(), nullable=True),
        sa.Column("reason", sa.String(length=200), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("scope", "user_id", name=op.f("pk_chat_mute_in")),
    )
    with op.batch_alter_table("chat_mute_in", schema=None) as b:
        b.create_index(b.f("ix_chat_mute_in_until"), ["until"], unique=False)


def downgrade() -> None:
    op.drop_table("chat_mute_in")
