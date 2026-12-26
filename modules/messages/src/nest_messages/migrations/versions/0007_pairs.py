"""conversations of two: one for each two members, a copy each, whom one lets write, what was shown to the moderators

Revision ID: messages_0007
Revises: messages_0006
Created: 2026-12-26
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "messages_0007"
down_revision: str | Sequence[str] | None = "messages_0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("messages_conversation") as b:
        b.add_column(sa.Column("pair", sa.String(length=50), nullable=True))
        b.add_column(sa.Column("starter_id", sa.Integer(), nullable=True))
        b.create_unique_constraint(b.f("uq_messages_conversation_pair"), ["pair"])
    with op.batch_alter_table("messages_participant") as b:
        b.add_column(sa.Column("read_id", sa.Integer(), nullable=False, server_default="0"))
        b.add_column(sa.Column("cleared_id", sa.Integer(), nullable=False, server_default="0"))
    op.create_table(
        "messages_choice",
        sa.Column("user_id", sa.Integer(), autoincrement=False, nullable=False),
        sa.Column("who", sa.String(length=10), nullable=False),
        sa.PrimaryKeyConstraint("user_id", name=op.f("pk_messages_choice")),
    )
    op.create_table(
        "messages_shown",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("message_id", sa.Integer(), nullable=False),
        sa.Column("sent_at", sa.DateTime(), nullable=False),
        sa.Column("sender_id", sa.Integer(), nullable=False),
        sa.Column("reporter_id", sa.Integer(), nullable=False),
        sa.Column("reason", sa.String(length=300), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("judged_at", sa.DateTime(), nullable=True),
        sa.Column("hidden", sa.Boolean(), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_messages_shown")),
        sa.UniqueConstraint("message_id", "sent_at", name=op.f("uq_messages_shown_message_id")),
    )
    with op.batch_alter_table("messages_shown") as b:
        b.create_index(b.f("ix_messages_shown_sender_id"), ["sender_id"], unique=False)
        b.create_index(b.f("ix_messages_shown_reporter_id"), ["reporter_id"], unique=False)
        b.create_index(b.f("ix_messages_shown_judged_at"), ["judged_at"], unique=False)
    op.create_table(
        "messages_shown_line",
        sa.Column("shown_id", sa.Integer(), nullable=False),
        sa.Column("message_id", sa.Integer(), autoincrement=False, nullable=False),
        sa.Column("sender_id", sa.Integer(), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("sent_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["shown_id"], ["messages_shown.id"], name=op.f("fk_messages_shown_line_shown_id_messages_shown"),
                                ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("shown_id", "message_id", name=op.f("pk_messages_shown_line")),
    )


def downgrade() -> None:
    op.drop_table("messages_shown_line")
    op.drop_table("messages_shown")
    op.drop_table("messages_choice")
    with op.batch_alter_table("messages_participant") as b:
        b.drop_column("cleared_id")
        b.drop_column("read_id")
    with op.batch_alter_table("messages_conversation") as b:
        b.drop_constraint(b.f("uq_messages_conversation_pair"), type_="unique")
        b.drop_column("starter_id")
        b.drop_column("pair")
