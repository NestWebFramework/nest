"""forum: profiles, thanks, pictures with posts, polls

Revision ID: forum_0008
Revises: forum_0007
Created: 2026-12-18 01:40:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "forum_0008"
down_revision: str | Sequence[str] | None = "forum_0007"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "forum_profile",
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("signature", sa.String(length=200), nullable=False),
        sa.Column("avatar", sa.String(length=200), nullable=False),
        sa.PrimaryKeyConstraint("user_id", name=op.f("pk_forum_profile")),
    )
    op.create_table(
        "forum_thanks",
        sa.Column("post_id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(["post_id"], ["forum_post.id"], name=op.f("fk_forum_thanks_post_id_forum_post"), ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("post_id", "user_id", name=op.f("pk_forum_thanks")),
    )
    with op.batch_alter_table("forum_thanks") as batch:
        batch.create_index(batch.f("ix_forum_thanks_user_id"), ["user_id"], unique=False)
    op.create_table(
        "forum_post_image",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("post_id", sa.Integer(), nullable=False),
        sa.Column("key", sa.String(length=200), nullable=False),
        sa.Column("width", sa.Integer(), nullable=False),
        sa.Column("height", sa.Integer(), nullable=False),
        sa.Column("size", sa.Integer(), nullable=False, server_default="0"),
        sa.ForeignKeyConstraint(["post_id"], ["forum_post.id"], name=op.f("fk_forum_post_image_post_id_forum_post"), ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_forum_post_image")),
    )
    with op.batch_alter_table("forum_post_image") as batch:
        batch.create_index(batch.f("ix_forum_post_image_post_id"), ["post_id"], unique=False)
    op.create_table(
        "forum_poll",
        sa.Column("topic_id", sa.Integer(), nullable=False),
        sa.Column("question", sa.String(length=300), nullable=False),
        sa.Column("closed", sa.Boolean(), nullable=False),
        sa.ForeignKeyConstraint(["topic_id"], ["forum_topic.id"], name=op.f("fk_forum_poll_topic_id_forum_topic"), ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("topic_id", name=op.f("pk_forum_poll")),
    )
    op.create_table(
        "forum_poll_option",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("topic_id", sa.Integer(), nullable=False),
        sa.Column("text", sa.String(length=200), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(["topic_id"], ["forum_poll.topic_id"], name=op.f("fk_forum_poll_option_topic_id_forum_poll"), ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_forum_poll_option")),
    )
    with op.batch_alter_table("forum_poll_option") as batch:
        batch.create_index(batch.f("ix_forum_poll_option_topic_id"), ["topic_id"], unique=False)
    op.create_table(
        "forum_poll_vote",
        sa.Column("topic_id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("option_id", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(["topic_id"], ["forum_poll.topic_id"], name=op.f("fk_forum_poll_vote_topic_id_forum_poll"), ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["option_id"], ["forum_poll_option.id"], name=op.f("fk_forum_poll_vote_option_id_forum_poll_option"), ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("topic_id", "user_id", name=op.f("pk_forum_poll_vote")),
    )
    with op.batch_alter_table("forum_poll_vote") as batch:
        batch.create_index(batch.f("ix_forum_poll_vote_option_id"), ["option_id"], unique=False)


def downgrade() -> None:
    op.drop_table("forum_poll_vote")
    op.drop_table("forum_poll_option")
    op.drop_table("forum_poll")
    op.drop_table("forum_post_image")
    op.drop_table("forum_thanks")
    op.drop_table("forum_profile")
