"""forum: a poll's last day; a mute that holds in a part of the site alone

Revision ID: forum_0011
Revises: forum_0010
Created: 2026-12-26 14:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "forum_0011"
down_revision: str | Sequence[str] | None = "forum_0010"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("forum_poll") as batch:
        batch.add_column(sa.Column("ends_at", sa.DateTime(), nullable=True))
    op.create_table(
        "forum_mute_in",
        sa.Column("scope", sa.String(length=120), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("until", sa.DateTime(), nullable=False),
        sa.Column("reason", sa.String(length=300), nullable=False),
        sa.Column("by_id", sa.Integer(), nullable=True),
        sa.PrimaryKeyConstraint("scope", "user_id", name=op.f("pk_forum_mute_in")),
    )


def downgrade() -> None:
    op.drop_table("forum_mute_in")
    with op.batch_alter_table("forum_poll") as batch:
        batch.drop_column("ends_at")
