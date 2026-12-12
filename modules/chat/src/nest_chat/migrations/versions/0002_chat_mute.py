"""a timed mute: an account kept from writing in the chat until a time

Revision ID: chat_0002
Revises: chat_0001
Created: 2026-12-12
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "chat_0002"
down_revision: str | Sequence[str] | None = "chat_0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "chat_mute",
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("until", sa.DateTime(), nullable=False),
        sa.Column("by_user_id", sa.Integer(), nullable=True),
        sa.Column("reason", sa.String(length=200), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("user_id", name=op.f("pk_chat_mute")),
    )
    with op.batch_alter_table("chat_mute", schema=None) as b:
        b.create_index(b.f("ix_chat_mute_until"), ["until"], unique=False)


def downgrade() -> None:
    op.drop_table("chat_mute")
