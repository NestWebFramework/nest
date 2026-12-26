"""the members' motifs, those held, and whose turn it is to be given one

Revision ID: avatars_0001
Revises:
Created: 2026-12-26
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "avatars_0001"
down_revision: str | Sequence[str] | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "avatars_motif",
        sa.Column("motif", sa.Integer(), autoincrement=False, nullable=False),
        sa.Column("colour", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=True),
        sa.Column("until", sa.Date(), nullable=True),
        sa.Column("changed_on", sa.Date(), nullable=True),
        sa.Column("changes", sa.Integer(), nullable=False),
        sa.PrimaryKeyConstraint("motif", name=op.f("pk_avatars_motif")),
        sa.UniqueConstraint("user_id", name=op.f("uq_avatars_motif_user_id")),
    )
    op.create_index("ix_avatars_motif_until", "avatars_motif", ["until"])
    turn = op.create_table(
        "avatars_turn",
        sa.Column("id", sa.Integer(), autoincrement=False, nullable=False),
        sa.Column("n", sa.Integer(), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_avatars_turn")),
    )
    op.bulk_insert(turn, [{"id": 1, "n": 0}])


def downgrade() -> None:
    op.drop_table("avatars_turn")
    op.drop_table("avatars_motif")
