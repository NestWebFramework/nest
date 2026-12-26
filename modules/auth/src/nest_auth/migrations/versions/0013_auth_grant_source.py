"""a role in a part of the site that another site told of: which, what it is called, until when it holds

Revision ID: auth_0013
Revises: auth_0012
Created: 2026-12-26
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "auth_0013"
down_revision: str | Sequence[str] | None = "auth_0012"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("auth_grant", sa.Column("source", sa.String(60), nullable=False, server_default=""))
    op.add_column("auth_grant", sa.Column("source_name", sa.String(120), nullable=False, server_default=""))
    op.add_column("auth_grant", sa.Column("until", sa.DateTime(), nullable=True))


def downgrade() -> None:
    op.execute("DELETE FROM auth_grant WHERE source <> ''")  # (without its source it would be one given by hand)
    op.drop_column("auth_grant", "until")
    op.drop_column("auth_grant", "source_name")
    op.drop_column("auth_grant", "source")
