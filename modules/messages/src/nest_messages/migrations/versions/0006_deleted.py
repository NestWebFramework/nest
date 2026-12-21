"""a member's conversations and dispatches deleted from their own lists

Revision ID: messages_0006
Revises: messages_0005
Created: 2026-12-21
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "messages_0006"
down_revision: str | Sequence[str] | None = "messages_0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    for table in ("messages_participant", "messages_delivery"):
        with op.batch_alter_table(table) as b:
            b.add_column(sa.Column("deleted", sa.Boolean(), nullable=False, server_default=sa.false()))


def downgrade() -> None:
    for table in ("messages_participant", "messages_delivery"):
        with op.batch_alter_table(table) as b:
            b.drop_column("deleted")
