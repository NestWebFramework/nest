"""keeper: servers that sleep (woken by another server's nest-host), sites asleep

Revision ID: keeper_0006
Revises: keeper_0005
Created: 2026-11-29 21:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "keeper_0006"
down_revision: str | Sequence[str] | None = "keeper_0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("keeper_server", schema=None) as batch_op:
        batch_op.add_column(sa.Column("wake_via", sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column("wake_name", sa.String(length=63), nullable=False, server_default=""))
        batch_op.create_foreign_key("fk_keeper_server_wake_via", "keeper_server", ["wake_via"], ["id"], ondelete="SET NULL")
    with op.batch_alter_table("keeper_site", schema=None) as batch_op:
        batch_op.add_column(sa.Column("asleep", sa.Boolean(), nullable=False, server_default=sa.false()))


def downgrade() -> None:
    with op.batch_alter_table("keeper_site", schema=None) as batch_op:
        batch_op.drop_column("asleep")
    with op.batch_alter_table("keeper_server", schema=None) as batch_op:
        batch_op.drop_constraint("fk_keeper_server_wake_via", type_="foreignkey")
        batch_op.drop_column("wake_name")
        batch_op.drop_column("wake_via")
