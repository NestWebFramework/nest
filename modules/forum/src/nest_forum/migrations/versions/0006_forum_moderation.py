"""forum: moderation (reports, mutes, a board's own moderators, edits kept, statuses, staff topics)

Revision ID: forum_0006
Revises: forum_0005
Created: 2026-12-18 00:40:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "forum_0006"
down_revision: str | Sequence[str] | None = "forum_0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("forum_board") as batch:
        batch.add_column(sa.Column("staff_topics", sa.Boolean(), nullable=False, server_default=sa.false()))
        batch.add_column(sa.Column("statuses", sa.String(length=500), nullable=False, server_default=""))
    with op.batch_alter_table("forum_topic") as batch:
        batch.add_column(sa.Column("status", sa.String(length=60), nullable=True))
    op.create_table(
        "forum_report",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("post_id", sa.Integer(), nullable=False),
        sa.Column("reporter_id", sa.Integer(), nullable=False),
        sa.Column("reason", sa.String(length=300), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("resolved", sa.Boolean(), nullable=False),
        sa.ForeignKeyConstraint(["post_id"], ["forum_post.id"], name=op.f("fk_forum_report_post_id_forum_post"), ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_forum_report")),
    )
    with op.batch_alter_table("forum_report") as batch:
        batch.create_index(batch.f("ix_forum_report_post_id"), ["post_id"], unique=False)
        batch.create_index(batch.f("ix_forum_report_resolved"), ["resolved"], unique=False)
    op.create_table(
        "forum_mute",
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("until", sa.DateTime(), nullable=False),
        sa.Column("reason", sa.String(length=300), nullable=False),
        sa.Column("by_id", sa.Integer(), nullable=True),
        sa.PrimaryKeyConstraint("user_id", name=op.f("pk_forum_mute")),
    )
    op.create_table(
        "forum_moderator",
        sa.Column("board_id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(["board_id"], ["forum_board.id"], name=op.f("fk_forum_moderator_board_id_forum_board"), ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("board_id", "user_id", name=op.f("pk_forum_moderator")),
    )
    op.create_table(
        "forum_post_edit",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("post_id", sa.Integer(), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("edited_at", sa.DateTime(), nullable=False),
        sa.Column("editor_id", sa.Integer(), nullable=True),
        sa.ForeignKeyConstraint(["post_id"], ["forum_post.id"], name=op.f("fk_forum_post_edit_post_id_forum_post"), ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_forum_post_edit")),
    )
    with op.batch_alter_table("forum_post_edit") as batch:
        batch.create_index(batch.f("ix_forum_post_edit_post_id"), ["post_id"], unique=False)


def downgrade() -> None:
    op.drop_table("forum_post_edit")
    op.drop_table("forum_moderator")
    op.drop_table("forum_mute")
    op.drop_table("forum_report")
    with op.batch_alter_table("forum_topic") as batch:
        batch.drop_column("status")
    with op.batch_alter_table("forum_board") as batch:
        batch.drop_column("statuses")
        batch.drop_column("staff_topics")
