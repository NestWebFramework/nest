"""forum: what each member has read (topics, boards, the whole forum), and the forum's state

Revision ID: forum_0005
Revises: forum_0004
Created: 2026-12-17 23:30:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "forum_0005"
down_revision: str | Sequence[str] | None = "forum_0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "forum_read",
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("topic_id", sa.Integer(), nullable=False),
        sa.Column("seen_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(
            ["topic_id"],
            ["forum_topic.id"],
            name=op.f("fk_forum_read_topic_id_forum_topic"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("user_id", "topic_id", name=op.f("pk_forum_read")),
    )
    with op.batch_alter_table("forum_read") as batch:
        batch.create_index(batch.f("ix_forum_read_topic_id"), ["topic_id"], unique=False)
    op.create_table(
        "forum_mark",
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("board_id", sa.Integer(), nullable=False),
        sa.Column("at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("user_id", "board_id", name=op.f("pk_forum_mark")),
    )
    op.create_table(
        "forum_state",
        sa.Column("key", sa.String(length=60), nullable=False),
        sa.Column("value", sa.String(length=200), nullable=False),
        sa.PrimaryKeyConstraint("key", name=op.f("pk_forum_state")),
    )


def downgrade() -> None:
    op.drop_table("forum_state")
    op.drop_table("forum_mark")
    with op.batch_alter_table("forum_read") as batch:
        batch.drop_index(batch.f("ix_forum_read_topic_id"))
    op.drop_table("forum_read")
