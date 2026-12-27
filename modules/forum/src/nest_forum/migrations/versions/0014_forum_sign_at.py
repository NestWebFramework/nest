"""forum: when a sign was put under a post; none is known of those put until now

Revision ID: forum_0014
Revises: forum_0013
Created: 2026-12-27 12:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "forum_0014"
down_revision: str | Sequence[str] | None = "forum_0013"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("forum_thanks") as batch:
        batch.add_column(sa.Column("at", sa.DateTime(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("forum_thanks") as batch:
        batch.drop_column("at")
