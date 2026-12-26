"""the panel opened by a step of its own: until when a session's opening counts, and who may set a first way in

Revision ID: auth_0011
Revises: auth_0010
Created: 2026-12-26
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "auth_0011"
down_revision: str | Sequence[str] | None = "auth_0010"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("auth_session", sa.Column("opened_at", sa.DateTime(), nullable=True))
    op.add_column("auth_session", sa.Column("enrol_until", sa.DateTime(), nullable=True))
    op.add_column("auth_user", sa.Column("panel_at", sa.DateTime(), nullable=True))


def downgrade() -> None:
    op.drop_column("auth_user", "panel_at")
    op.drop_column("auth_session", "enrol_until")
    op.drop_column("auth_session", "opened_at")
