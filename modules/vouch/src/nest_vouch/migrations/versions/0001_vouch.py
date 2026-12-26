"""members of other sites and their accounts here, the notes already used

Revision ID: vouch_0001
Revises:
Created: 2026-12-26
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "vouch_0001"
down_revision: str | Sequence[str] | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "vouch_identity",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("iss", sa.String(40), nullable=False),
        sa.Column("sub", sa.String(64), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_vouch_identity")),
        sa.UniqueConstraint("iss", "sub", name=op.f("uq_vouch_identity_iss")),
    )
    op.create_index("ix_vouch_identity_user_id", "vouch_identity", ["user_id"])
    op.create_table(
        "vouch_used",
        sa.Column("nonce", sa.String(64), nullable=False),
        sa.Column("at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("nonce", name=op.f("pk_vouch_used")),
    )
    op.create_index("ix_vouch_used_at", "vouch_used", ["at"])


def downgrade() -> None:
    op.drop_table("vouch_used")
    op.drop_table("vouch_identity")
