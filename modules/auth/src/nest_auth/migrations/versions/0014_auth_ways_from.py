"""since when what an account has set on it counts as a way into the panel: when it was first given a role that gives rights

Revision ID: auth_0014
Revises: auth_0013
Created: 2026-12-26
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "auth_0014"
down_revision: str | Sequence[str] | None = "auth_0013"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("auth_user", sa.Column("ways_from", sa.DateTime(), nullable=True))


def downgrade() -> None:
    op.drop_column("auth_user", "ways_from")
