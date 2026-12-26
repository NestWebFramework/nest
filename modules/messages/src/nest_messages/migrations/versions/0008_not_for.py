"""conversations of two: a message one of them has no more, though it is after the last one they deleted

Revision ID: messages_0008
Revises: messages_0007
Created: 2026-12-26
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "messages_0008"
down_revision: str | Sequence[str] | None = "messages_0007"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("messages_message") as b:
        b.add_column(sa.Column("not_for", sa.Integer(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("messages_message") as b:
        b.drop_column("not_for")
