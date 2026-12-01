"""chat

Revision ID: chat_0001
Revises:
Created: 2026-12-01 23:30:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "chat_0001"
down_revision: str | Sequence[str] | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "chat_message",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("room", sa.String(length=160), nullable=False),
        sa.Column("speaker", sa.String(length=80), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=True),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("hidden", sa.Boolean(), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_chat_message")),
    )
    with op.batch_alter_table("chat_message", schema=None) as b:
        b.create_index(b.f("ix_chat_message_room"), ["room"], unique=False)
        b.create_index(b.f("ix_chat_message_speaker"), ["speaker"], unique=False)
        b.create_index(b.f("ix_chat_message_user_id"), ["user_id"], unique=False)
        b.create_index(b.f("ix_chat_message_created_at"), ["created_at"], unique=False)
    op.create_table(
        "chat_member",
        sa.Column("room", sa.String(length=160), nullable=False),
        sa.Column("speaker", sa.String(length=80), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("last_read", sa.Integer(), nullable=False),
        sa.Column("last_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("room", "speaker", name=op.f("pk_chat_member")),
    )
    with op.batch_alter_table("chat_member", schema=None) as b:
        b.create_index(b.f("ix_chat_member_speaker"), ["speaker"], unique=False)
        b.create_index(b.f("ix_chat_member_last_at"), ["last_at"], unique=False)
    op.create_table(
        "chat_block",
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("speaker", sa.String(length=80), nullable=False),
        sa.PrimaryKeyConstraint("user_id", "speaker", name=op.f("pk_chat_block")),
    )
    op.create_table(
        "chat_report",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("message_id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("reason", sa.String(length=200), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("resolved", sa.Boolean(), nullable=False),
        sa.ForeignKeyConstraint(
            ["message_id"],
            ["chat_message.id"],
            name=op.f("fk_chat_report_message_id_chat_message"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_chat_report")),
    )
    with op.batch_alter_table("chat_report", schema=None) as b:
        b.create_index(b.f("ix_chat_report_message_id"), ["message_id"], unique=False)
        b.create_index(b.f("ix_chat_report_resolved"), ["resolved"], unique=False)


def downgrade() -> None:
    op.drop_table("chat_report")
    op.drop_table("chat_block")
    op.drop_table("chat_member")
    op.drop_table("chat_message")
