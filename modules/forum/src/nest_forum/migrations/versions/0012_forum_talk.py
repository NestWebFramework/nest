"""forum: a board whose topics are another module's discussions, a post's part there, a notice of a step

Revision ID: forum_0012
Revises: forum_0011
Created: 2026-12-26 16:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "forum_0012"
down_revision: str | Sequence[str] | None = "forum_0011"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("forum_board") as batch:
        batch.add_column(sa.Column("owner", sa.String(length=60), nullable=False, server_default=""))
    with op.batch_alter_table("forum_post") as batch:
        batch.add_column(sa.Column("part", sa.String(length=20), nullable=False, server_default=""))
    with op.batch_alter_table("forum_notice") as batch:
        batch.add_column(sa.Column("what", sa.String(length=120), nullable=False, server_default=""))


def downgrade() -> None:
    with op.batch_alter_table("forum_notice") as batch:
        batch.drop_column("what")
    with op.batch_alter_table("forum_post") as batch:
        batch.drop_column("part")
    with op.batch_alter_table("forum_board") as batch:
        batch.drop_column("owner")
