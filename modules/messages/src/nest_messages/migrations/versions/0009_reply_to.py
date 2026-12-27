"""conversations of two: the message a message answers

Revision ID: messages_0009
Revises: messages_0008
Created: 2026-12-27
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "messages_0009"
down_revision: str | Sequence[str] | None = "messages_0008"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("messages_message") as b:
        b.add_column(sa.Column("reply_to", sa.Integer(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("messages_message") as b:
        b.drop_column("reply_to")
