"""forum: which sign a member put under a post; the thanks given until now had no name shown, and have none

Revision ID: forum_0013
Revises: forum_0012
Created: 2026-12-27 08:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "forum_0013"
down_revision: str | Sequence[str] | None = "forum_0012"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("forum_thanks") as batch:
        batch.add_column(sa.Column("sign", sa.String(length=20), nullable=False, server_default="thanks"))
    op.execute(sa.text("UPDATE forum_thanks SET sign = 'old'"))


def downgrade() -> None:
    with op.batch_alter_table("forum_thanks") as batch:
        batch.drop_column("sign")
