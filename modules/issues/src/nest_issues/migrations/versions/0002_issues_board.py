"""issues: the board (published reports, the admins' public answers; votes and replies are
the rating and comments modules')

Revision ID: issues_0002
Revises: issues_0001
Created: 2026-11-30 19:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "issues_0002"
down_revision: str | Sequence[str] | None = "issues_0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("issues_issue", schema=None) as batch_op:
        batch_op.add_column(sa.Column("public", sa.Boolean(), nullable=False, server_default=sa.false()))
        batch_op.add_column(sa.Column("public_title", sa.String(length=200), nullable=False, server_default=""))
        batch_op.add_column(sa.Column("public_title_en", sa.String(length=200), nullable=False, server_default=""))
        batch_op.add_column(sa.Column("published_at", sa.DateTime(), nullable=True))
        batch_op.create_index(batch_op.f("ix_issues_issue_public"), ["public"], unique=False)
    with op.batch_alter_table("issues_note", schema=None) as batch_op:
        batch_op.add_column(sa.Column("public", sa.Boolean(), nullable=False, server_default=sa.false()))


def downgrade() -> None:
    with op.batch_alter_table("issues_note", schema=None) as batch_op:
        batch_op.drop_column("public")
    with op.batch_alter_table("issues_issue", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_issues_issue_public"))
        for column in ("published_at", "public_title_en", "public_title", "public"):
            batch_op.drop_column(column)
