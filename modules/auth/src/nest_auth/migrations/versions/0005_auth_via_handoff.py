"""an account made by a keeper's hand-off, marked: only such an account takes a hand-off's roles

Revision ID: auth_0005
Revises: auth_0004
Created: 2026-12-12
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "auth_0005"
down_revision: str | Sequence[str] | None = "auth_0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("auth_user") as b:
        b.add_column(sa.Column("via_handoff", sa.Boolean(), nullable=False, server_default=sa.false()))
    # those a hand-off made before: an email and no password (no other way makes one)
    op.execute(
        sa.text("UPDATE auth_user SET via_handoff = :yes WHERE email IS NOT NULL AND password_hash IS NULL").bindparams(
            yes=True
        )
    )


def downgrade() -> None:
    with op.batch_alter_table("auth_user") as b:
        b.drop_column("via_handoff")
