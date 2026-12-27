"""who was answered or named, until when they have seen it; the line at the head of a room

Revision ID: hub_0003
Revises: hub_0002
Created: 2026-12-27
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "hub_0003"
down_revision: str | Sequence[str] | None = "hub_0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "hub_notice",
        sa.Column("user_id", sa.Integer(), autoincrement=False, nullable=False),
        sa.Column("message_id", sa.Integer(), autoincrement=False, nullable=False),
        sa.Column("kind", sa.String(length=10), nullable=False),
        sa.Column("at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("user_id", "message_id", name=op.f("pk_hub_notice")),
    )
    with op.batch_alter_table("hub_notice", schema=None) as b:
        b.create_index(b.f("ix_hub_notice_message_id"), ["message_id"], unique=False)
        b.create_index(b.f("ix_hub_notice_at"), ["at"], unique=False)
    op.create_table(
        "hub_look",
        sa.Column("user_id", sa.Integer(), autoincrement=False, nullable=False),
        sa.Column("seen_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("user_id", name=op.f("pk_hub_look")),
    )
    with op.batch_alter_table("hub_room", schema=None) as b:
        b.add_column(sa.Column("pinned", sa.JSON(none_as_null=True), nullable=True))
        b.add_column(sa.Column("pinned_to", sa.String(length=300), nullable=False, server_default=""))
        b.add_column(sa.Column("pinned_until", sa.DateTime(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("hub_room", schema=None) as b:
        for column in ("pinned_until", "pinned_to", "pinned"):
            b.drop_column(column)
    op.drop_table("hub_look")
    op.drop_table("hub_notice")
