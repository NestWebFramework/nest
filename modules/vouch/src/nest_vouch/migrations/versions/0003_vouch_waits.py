"""whether the site a member came from may be told how much waits for them here

Revision ID: vouch_0003
Revises: vouch_0002
Created: 2026-12-29
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "vouch_0003"
down_revision: str | Sequence[str] | None = "vouch_0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("vouch_identity", sa.Column("waits", sa.Boolean(), nullable=True))


def downgrade() -> None:
    op.drop_column("vouch_identity", "waits")
