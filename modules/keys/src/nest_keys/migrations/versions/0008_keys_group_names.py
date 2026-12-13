"""a group's invitation named its accounts after itself: its name is its label, never theirs

Revision ID: keys_0008
Revises: keys_0007
Created: 2026-12-13
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "keys_0008"
down_revision: str | Sequence[str] | None = "keys_0007"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    bind = op.get_bind()
    if "auth_user" not in sa.inspect(bind).get_table_names():
        return
    rows = bind.execute(sa.text("SELECT name, accounts FROM keys_invite WHERE uses > 1 AND name <> '' AND accounts <> ''"))
    for name, accounts in rows.fetchall():
        for uid in {int(x) for x in str(accounts).split() if x.isdigit()}:
            bind.execute(sa.text("UPDATE auth_user SET name = '' WHERE id = :id AND name = :name"), {"id": uid, "name": name})


def downgrade() -> None:
    pass
