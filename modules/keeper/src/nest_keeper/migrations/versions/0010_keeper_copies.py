"""keeper: a site's backups copied or not, and how many copies kept

Revision ID: keeper_0010
Revises: keeper_0009
Created: 2026-12-18 07:40:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "keeper_0010"
down_revision: str | Sequence[str] | None = "keeper_0009"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("keeper_site", schema=None) as batch_op:
        batch_op.add_column(sa.Column("copy_backups", sa.Boolean(), nullable=False, server_default=sa.true()))
        batch_op.add_column(sa.Column("copies_keep", sa.Integer(), nullable=False, server_default="0"))


def downgrade() -> None:
    with op.batch_alter_table("keeper_site", schema=None) as batch_op:
        batch_op.drop_column("copies_keep")
        batch_op.drop_column("copy_backups")
