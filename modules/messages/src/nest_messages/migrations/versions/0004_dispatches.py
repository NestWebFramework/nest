"""dispatches: one letter to many, one way (an office's, the administration's), each recipient's copy, and their reports

Revision ID: messages_0004
Revises: messages_0003
Created: 2026-12-21
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "messages_0004"
down_revision: str | Sequence[str] | None = "messages_0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "messages_dispatch",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("kind", sa.String(length=20), nullable=False),
        sa.Column("scope", sa.String(length=80), nullable=False),
        sa.Column("seal", sa.String(length=160), nullable=False),
        sa.Column("mark", sa.String(length=60), nullable=False),
        sa.Column("audience", sa.String(length=200), nullable=False),
        sa.Column("sender_id", sa.Integer(), nullable=False),
        sa.Column("sender_name", sa.String(length=120), nullable=False),
        sa.Column("reply_to", sa.Integer(), nullable=True),
        sa.Column("subject", sa.String(length=200), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("recipients", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("hidden", sa.Boolean(), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_messages_dispatch")),
    )
    with op.batch_alter_table("messages_dispatch") as b:
        b.create_index(b.f("ix_messages_dispatch_kind"), ["kind"], unique=False)
        b.create_index(b.f("ix_messages_dispatch_scope"), ["scope"], unique=False)
        b.create_index(b.f("ix_messages_dispatch_sender_id"), ["sender_id"], unique=False)
        b.create_index(b.f("ix_messages_dispatch_created_at"), ["created_at"], unique=False)
    op.create_table(
        "messages_delivery",
        sa.Column("dispatch_id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("arrives_at", sa.DateTime(), nullable=True),
        sa.Column("read_at", sa.DateTime(), nullable=True),
        sa.Column("archived", sa.Boolean(), nullable=False),
        sa.ForeignKeyConstraint(["dispatch_id"], ["messages_dispatch.id"],
                                name=op.f("fk_messages_delivery_dispatch_id_messages_dispatch"), ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("dispatch_id", "user_id", name=op.f("pk_messages_delivery")),
    )
    with op.batch_alter_table("messages_delivery") as b:
        b.create_index(b.f("ix_messages_delivery_user_id"), ["user_id"], unique=False)
    op.create_table(
        "messages_dispatch_report",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("dispatch_id", sa.Integer(), nullable=False),
        sa.Column("reporter_id", sa.Integer(), nullable=False),
        sa.Column("reason", sa.String(length=300), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("resolved", sa.Boolean(), nullable=False),
        sa.ForeignKeyConstraint(["dispatch_id"], ["messages_dispatch.id"],
                                name=op.f("fk_messages_dispatch_report_dispatch_id_messages_dispatch"), ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_messages_dispatch_report")),
    )
    with op.batch_alter_table("messages_dispatch_report") as b:
        b.create_index(b.f("ix_messages_dispatch_report_dispatch_id"), ["dispatch_id"], unique=False)
        b.create_index(b.f("ix_messages_dispatch_report_resolved"), ["resolved"], unique=False)


def downgrade() -> None:
    op.drop_table("messages_dispatch_report")
    op.drop_table("messages_delivery")
    op.drop_table("messages_dispatch")
