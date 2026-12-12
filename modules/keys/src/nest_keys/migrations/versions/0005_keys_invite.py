"""one-time invitations: a link that makes an account with a role (a tester's), once

Revision ID: keys_0005
Revises: keys_0004
Created: 2026-12-12
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "keys_0005"
down_revision: str | Sequence[str] | None = "keys_0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "keys_invite",
        sa.Column("id", sa.String(64), nullable=False),
        sa.Column("role", sa.String(40), nullable=False),
        sa.Column("name", sa.String(120), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("expires_at", sa.DateTime(), nullable=False),
        sa.Column("used_at", sa.DateTime(), nullable=True),
        sa.Column("used_by", sa.Integer(), nullable=True),
        sa.PrimaryKeyConstraint("id", name="pk_keys_invite"),
    )
    op.create_index("ix_keys_invite_expires_at", "keys_invite", ["expires_at"])


def downgrade() -> None:
    op.drop_index("ix_keys_invite_expires_at", table_name="keys_invite")
    op.drop_table("keys_invite")
