"""names as they were, blocks, reports, hidden messages

Revision ID: messages_0002
Revises: messages_0001
Created: 2026-12-10
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "messages_0002"
down_revision: str | Sequence[str] | None = "messages_0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("messages_participant") as b:
        b.add_column(sa.Column("name", sa.String(120), nullable=False, server_default=""))
    with op.batch_alter_table("messages_message") as b:
        b.add_column(sa.Column("sender_name", sa.String(120), nullable=False, server_default=""))
        b.add_column(sa.Column("hidden", sa.Boolean(), nullable=False, server_default=sa.false()))
    op.create_table(
        "messages_block",
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("blocked_id", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(120), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("user_id", "blocked_id", name=op.f("pk_messages_block")),
    )
    op.create_table(
        "messages_report",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("message_id", sa.Integer(), nullable=False),
        sa.Column("reporter_id", sa.Integer(), nullable=False),
        sa.Column("reason", sa.String(300), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("resolved", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.ForeignKeyConstraint(["message_id"], ["messages_message.id"], name=op.f("fk_messages_report_message_id_messages_message"), ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_messages_report")),
    )
    with op.batch_alter_table("messages_report") as b:
        b.create_index(b.f("ix_messages_report_message_id"), ["message_id"], unique=False)
        b.create_index(b.f("ix_messages_report_resolved"), ["resolved"], unique=False)


def downgrade() -> None:
    op.drop_table("messages_report")
    op.drop_table("messages_block")
    with op.batch_alter_table("messages_message") as b:
        b.drop_column("hidden")
        b.drop_column("sender_name")
    with op.batch_alter_table("messages_participant") as b:
        b.drop_column("name")
