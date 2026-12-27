"""answers, signs, one's own message corrected or deleted, the words a report was about

Revision ID: chat_0004
Revises: chat_0003
Created: 2026-12-27
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "chat_0004"
down_revision: str | Sequence[str] | None = "chat_0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("chat_message", schema=None) as b:
        b.add_column(sa.Column("reply_to", sa.Integer(), nullable=True))
        b.add_column(sa.Column("version", sa.Integer(), nullable=False, server_default="0"))
        b.add_column(sa.Column("first", sa.Boolean(), nullable=False, server_default=sa.false()))
        b.add_column(sa.Column("edited_at", sa.DateTime(), nullable=True))
        b.add_column(sa.Column("first_body", sa.Text(), nullable=True))
        b.add_column(sa.Column("gone_at", sa.DateTime(), nullable=True))
    with op.batch_alter_table("chat_report", schema=None) as b:
        b.add_column(sa.Column("body", sa.Text(), nullable=True))
        b.add_column(sa.Column("first_body", sa.Text(), nullable=True))
    op.create_table(
        "chat_sign",
        sa.Column("message_id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("speaker", sa.String(length=80), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("sign", sa.String(length=20), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(
            ["message_id"],
            ["chat_message.id"],
            name=op.f("fk_chat_sign_message_id_chat_message"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("message_id", "user_id", name=op.f("pk_chat_sign")),
    )
    with op.batch_alter_table("chat_sign", schema=None) as b:
        b.create_index(b.f("ix_chat_sign_user_id"), ["user_id"], unique=False)
    # each account's first message in the rooms, of those still kept (later the old ones are gone, and nobody could say)
    message, member = sa.table("chat_message", sa.column("id"), sa.column("user_id"), sa.column("room"), sa.column("first")), sa.table("chat_member", sa.column("room"))
    firsts = (
        sa.select(sa.func.min(message.c.id))
        .where(message.c.user_id.is_not(None), message.c.room.not_in(sa.select(member.c.room)))
        .group_by(message.c.user_id)
    )
    op.execute(message.update().where(message.c.id.in_(firsts)).values(first=sa.true()))
    # what waits to be judged keeps its words from now on, as each report will
    words, report = sa.table("chat_message", sa.column("id"), sa.column("body")), sa.table("chat_report", sa.column("message_id"), sa.column("resolved"), sa.column("body"))
    its = sa.select(words.c.body).where(words.c.id == report.c.message_id).scalar_subquery()
    op.execute(report.update().where(report.c.resolved.is_(sa.false())).values(body=its))


def downgrade() -> None:
    # a deleted message has no words: without the mark it would be shown empty
    op.execute(sa.text("DELETE FROM chat_message WHERE gone_at IS NOT NULL"))
    op.drop_table("chat_sign")
    with op.batch_alter_table("chat_report", schema=None) as b:
        b.drop_column("first_body")
        b.drop_column("body")
    with op.batch_alter_table("chat_message", schema=None) as b:
        for column in ("gone_at", "first_body", "edited_at", "first", "version", "reply_to"):
            b.drop_column(column)
