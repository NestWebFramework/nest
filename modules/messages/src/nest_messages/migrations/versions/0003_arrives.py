"""when a message reaches the others (a game's courier)

Revision ID: messages_0003
Revises: messages_0002
Created: 2026-12-11
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "messages_0003"
down_revision: str | Sequence[str] | None = "messages_0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("messages_message") as b:
        b.add_column(sa.Column("arrives_at", sa.DateTime(), nullable=True))
        b.create_index(b.f("ix_messages_message_arrives_at"), ["arrives_at"], unique=False)


def downgrade() -> None:
    with op.batch_alter_table("messages_message") as b:
        b.drop_index(b.f("ix_messages_message_arrives_at"))
        b.drop_column("arrives_at")
