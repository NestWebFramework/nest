"""issues: its writer's choice who may see it, the team's answer to that, its steps' days, why it is no fault

Revision ID: issues_0004
Revises: issues_0003
Created: 2026-12-26 13:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "issues_0004"
down_revision: str | Sequence[str] | None = "issues_0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("issues_issue", schema=None) as batch_op:
        batch_op.add_column(sa.Column("title", sa.String(length=120), nullable=False, server_default=""))
        batch_op.add_column(sa.Column("share", sa.Boolean(), nullable=True))  # (what was sent before was never asked)
        batch_op.add_column(sa.Column("held", sa.Boolean(), nullable=False, server_default=sa.false()))
        batch_op.add_column(sa.Column("words", sa.Boolean(), nullable=False, server_default=sa.false()))
        batch_op.add_column(sa.Column("steps", sa.Text(), nullable=False, server_default="{}"))
        batch_op.add_column(sa.Column("reason", sa.String(length=500), nullable=False, server_default=""))


def downgrade() -> None:
    with op.batch_alter_table("issues_issue", schema=None) as batch_op:
        for column in ("reason", "steps", "words", "held", "share", "title"):
            batch_op.drop_column(column)
