"""forum: topics and boards followed, notices, members' choices, their browsers for push

Revision ID: forum_0007
Revises: forum_0006
Created: 2026-12-18 01:10:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "forum_0007"
down_revision: str | Sequence[str] | None = "forum_0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "forum_topic_follow",
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("topic_id", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(["topic_id"], ["forum_topic.id"], name=op.f("fk_forum_topic_follow_topic_id_forum_topic"), ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("user_id", "topic_id", name=op.f("pk_forum_topic_follow")),
    )
    with op.batch_alter_table("forum_topic_follow") as batch:
        batch.create_index(batch.f("ix_forum_topic_follow_topic_id"), ["topic_id"], unique=False)
    op.create_table(
        "forum_board_follow",
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("board_id", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(["board_id"], ["forum_board.id"], name=op.f("fk_forum_board_follow_board_id_forum_board"), ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("user_id", "board_id", name=op.f("pk_forum_board_follow")),
    )
    with op.batch_alter_table("forum_board_follow") as batch:
        batch.create_index(batch.f("ix_forum_board_follow_board_id"), ["board_id"], unique=False)
    op.create_table(
        "forum_notice",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("kind", sa.String(length=20), nullable=False),
        sa.Column("post_id", sa.Integer(), nullable=False),
        sa.Column("actor_id", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("read", sa.Boolean(), nullable=False),
        sa.Column("mailed", sa.Boolean(), nullable=False),
        sa.ForeignKeyConstraint(["post_id"], ["forum_post.id"], name=op.f("fk_forum_notice_post_id_forum_post"), ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_forum_notice")),
    )
    with op.batch_alter_table("forum_notice") as batch:
        batch.create_index(batch.f("ix_forum_notice_user_id"), ["user_id"], unique=False)
        batch.create_index(batch.f("ix_forum_notice_post_id"), ["post_id"], unique=False)
        batch.create_index(batch.f("ix_forum_notice_created_at"), ["created_at"], unique=False)
    op.create_table(
        "forum_prefs",
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("auto_follow", sa.Boolean(), nullable=False),
        sa.Column("email_daily", sa.Boolean(), nullable=False),
        sa.Column("push", sa.Boolean(), nullable=False),
        sa.PrimaryKeyConstraint("user_id", name=op.f("pk_forum_prefs")),
    )
    op.create_table(
        "forum_push_endpoint",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("endpoint", sa.String(length=1000), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_forum_push_endpoint")),
        sa.UniqueConstraint("endpoint", name=op.f("uq_forum_push_endpoint_endpoint")),
    )
    with op.batch_alter_table("forum_push_endpoint") as batch:
        batch.create_index(batch.f("ix_forum_push_endpoint_user_id"), ["user_id"], unique=False)


def downgrade() -> None:
    op.drop_table("forum_push_endpoint")
    op.drop_table("forum_prefs")
    op.drop_table("forum_notice")
    op.drop_table("forum_board_follow")
    op.drop_table("forum_topic_follow")
