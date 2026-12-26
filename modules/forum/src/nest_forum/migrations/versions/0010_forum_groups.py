"""forum: a board's group, its line of notice, whether members support its topics

Revision ID: forum_0010
Revises: forum_0009
Created: 2026-12-26 10:30:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "forum_0010"
down_revision: str | Sequence[str] | None = "forum_0009"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("forum_board") as batch:
        batch.add_column(sa.Column("group_key", sa.String(length=60), nullable=False, server_default=""))
        batch.add_column(sa.Column("notice", sa.String(length=500), nullable=False, server_default=""))
        batch.add_column(sa.Column("support", sa.Boolean(), nullable=False, server_default=sa.false()))


def downgrade() -> None:
    with op.batch_alter_table("forum_board") as batch:
        batch.drop_column("support")
        batch.drop_column("notice")
        batch.drop_column("group_key")
