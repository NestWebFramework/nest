"""a group's invitation shown again (its code kept, its link being public); the accounts each made

Revision ID: keys_0007
Revises: keys_0006
Created: 2026-12-12
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "keys_0007"
down_revision: str | Sequence[str] | None = "keys_0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("keys_invite") as b:
        b.add_column(sa.Column("code", sa.String(64), nullable=True))
        b.add_column(sa.Column("accounts", sa.Text(), nullable=False, server_default=""))
    op.execute(sa.text("UPDATE keys_invite SET accounts = CAST(used_by AS VARCHAR(20)) WHERE used_by IS NOT NULL"))


def downgrade() -> None:
    with op.batch_alter_table("keys_invite") as b:
        b.drop_column("accounts")
        b.drop_column("code")
