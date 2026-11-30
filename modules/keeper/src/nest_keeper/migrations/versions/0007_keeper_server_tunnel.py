"""keeper: each server's Cloudflare tunnel

Revision ID: keeper_0007
Revises: keeper_0006
Created: 2026-11-30 16:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "keeper_0007"
down_revision: str | Sequence[str] | None = "keeper_0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("keeper_server", schema=None) as batch_op:
        batch_op.add_column(sa.Column("tunnel", sa.String(length=64), nullable=False, server_default=""))


def downgrade() -> None:
    with op.batch_alter_table("keeper_server", schema=None) as batch_op:
        batch_op.drop_column("tunnel")
