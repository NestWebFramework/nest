"""keeper: sites upgraded by hand or when a release is announced

Revision ID: keeper_0009
Revises: keeper_0008
Created: 2026-11-30 18:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "keeper_0009"
down_revision: str | Sequence[str] | None = "keeper_0008"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("keeper_site", schema=None) as batch_op:
        batch_op.add_column(sa.Column("upgrades", sa.String(length=10), nullable=False, server_default="hand"))
        batch_op.add_column(sa.Column("available", sa.String(length=80), nullable=False, server_default=""))


def downgrade() -> None:
    with op.batch_alter_table("keeper_site", schema=None) as batch_op:
        batch_op.drop_column("available")
        batch_op.drop_column("upgrades")
