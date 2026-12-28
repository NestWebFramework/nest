"""The places a gallery's photos show, for the sites about them.

Revision ID: gallery_0005
Revises: gallery_0004
Created: 2026-12-28
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "gallery_0005"
down_revision: str | Sequence[str] | None = "gallery_0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "gallery_place",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("collection_id", sa.Integer(), nullable=False),
        sa.Column("ref", sa.String(length=100), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("detail", sa.String(length=200), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(["collection_id"], ["gallery_collection.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("collection_id", "ref"),
    )
    op.create_index("ix_gallery_place_collection_id", "gallery_place", ["collection_id"])
    op.create_index("ix_gallery_place_ref", "gallery_place", ["ref"])
    op.add_column(
        "gallery_collection",
        sa.Column("placed", sa.Boolean(), nullable=False, server_default=sa.false()),
    )


def downgrade() -> None:
    op.drop_column("gallery_collection", "placed")
    op.drop_index("ix_gallery_place_ref", table_name="gallery_place")
    op.drop_index("ix_gallery_place_collection_id", table_name="gallery_place")
    op.drop_table("gallery_place")
