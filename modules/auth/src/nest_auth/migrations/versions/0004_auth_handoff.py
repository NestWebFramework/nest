"""hand-off tokens' nonces (a keeper's sign-in, good once)

Revision ID: auth_0004
Revises: auth_0003
Created: 2026-12-08
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "auth_0004"
down_revision: str | Sequence[str] | None = "auth_0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "auth_handoff",
        sa.Column("nonce", sa.String(64), primary_key=True),
        sa.Column("at", sa.DateTime(), nullable=False),
    )
    op.create_index("ix_auth_handoff_at", "auth_handoff", ["at"])


def downgrade() -> None:
    op.drop_index("ix_auth_handoff_at", table_name="auth_handoff")
    op.drop_table("auth_handoff")
