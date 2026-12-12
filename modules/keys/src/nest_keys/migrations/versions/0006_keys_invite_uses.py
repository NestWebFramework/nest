"""a group's invitation: an invitation good for so many accounts

Revision ID: keys_0006
Revises: keys_0005
Created: 2026-12-12
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "keys_0006"
down_revision: str | Sequence[str] | None = "keys_0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("keys_invite") as b:
        b.add_column(sa.Column("uses", sa.Integer(), nullable=False, server_default="1"))
        b.add_column(sa.Column("used", sa.Integer(), nullable=False, server_default="0"))
    op.execute(sa.text("UPDATE keys_invite SET used = 1 WHERE used_at IS NOT NULL"))


def downgrade() -> None:
    with op.batch_alter_table("keys_invite") as b:
        b.drop_column("used")
        b.drop_column("uses")
