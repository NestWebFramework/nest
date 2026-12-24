"""how a session was opened: one opened by the account's key alone does not reach the admin panel

Revision ID: auth_0008
Revises: auth_0007
Created: 2026-12-24
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "auth_0008"
down_revision: str | Sequence[str] | None = "auth_0007"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("auth_session") as b:
        b.add_column(sa.Column("via", sa.String(12), nullable=False, server_default=""))
    # a device's session of before (it slides by its own days) may have been opened by a key, by a
    # passkey or as its account was made, and nothing says which: taken as a key's. Whoever has another
    # way in signs in once more for the panel; the site itself stays open to all of them
    op.execute(sa.text("UPDATE auth_session SET via = 'key' WHERE slide_days IS NOT NULL"))


def downgrade() -> None:
    with op.batch_alter_table("auth_session") as b:
        b.drop_column("via")
