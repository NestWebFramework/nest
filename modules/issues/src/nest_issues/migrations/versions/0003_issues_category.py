"""issues: a published one's category on the board

Revision ID: issues_0003
Revises: issues_0002
Created: 2026-11-30 21:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "issues_0003"
down_revision: str | Sequence[str] | None = "issues_0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("issues_issue", schema=None) as batch_op:
        batch_op.add_column(sa.Column("category", sa.String(length=40), nullable=False, server_default=""))


def downgrade() -> None:
    with op.batch_alter_table("issues_issue", schema=None) as batch_op:
        batch_op.drop_column("category")
