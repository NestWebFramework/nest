"""when a site last told what role its member has, and since when it does not answer

Revision ID: vouch_0002
Revises: vouch_0001
Created: 2026-12-26
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "vouch_0002"
down_revision: str | Sequence[str] | None = "vouch_0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("vouch_identity", sa.Column("role_at", sa.DateTime(), nullable=True))
    op.add_column("vouch_identity", sa.Column("silent_since", sa.DateTime(), nullable=True))


def downgrade() -> None:
    op.drop_column("vouch_identity", "silent_since")
    op.drop_column("vouch_identity", "role_at")
