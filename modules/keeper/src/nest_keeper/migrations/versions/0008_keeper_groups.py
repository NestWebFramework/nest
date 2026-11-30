"""keeper: groups of sites, nested

Revision ID: keeper_0008
Revises: keeper_0007
Created: 2026-11-30 17:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "keeper_0008"
down_revision: str | Sequence[str] | None = "keeper_0007"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "keeper_group",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(length=80), nullable=False),
        sa.Column("parent_id", sa.Integer(), nullable=True),
        sa.Column("position", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("folded", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.ForeignKeyConstraint(["parent_id"], ["keeper_group.id"], name="fk_keeper_group_parent_id", ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_keeper_group")),
    )
    with op.batch_alter_table("keeper_site", schema=None) as batch_op:
        batch_op.add_column(sa.Column("group_id", sa.Integer(), nullable=True))
        batch_op.create_foreign_key("fk_keeper_site_group_id", "keeper_group", ["group_id"], ["id"], ondelete="SET NULL")


def downgrade() -> None:
    with op.batch_alter_table("keeper_site", schema=None) as batch_op:
        batch_op.drop_constraint("fk_keeper_site_group_id", type_="foreignkey")
        batch_op.drop_column("group_id")
    op.drop_table("keeper_group")
