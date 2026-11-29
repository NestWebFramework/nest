"""A gallery's page (the photos of a page of the site) and a photo's credit.

Revision ID: gallery_0004
Revises: gallery_0003
Created: 2026-11-29
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "gallery_0004"
down_revision: str | Sequence[str] | None = "gallery_0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("gallery_collection", schema=None) as batch_op:
        batch_op.add_column(sa.Column("page", sa.String(length=300), nullable=False, server_default=""))
        batch_op.create_index(batch_op.f("ix_gallery_collection_page"), ["page"], unique=False)
    with op.batch_alter_table("gallery_photo", schema=None) as batch_op:
        batch_op.add_column(sa.Column("credit", sa.String(length=200), nullable=False, server_default=""))


def downgrade() -> None:
    with op.batch_alter_table("gallery_photo", schema=None) as batch_op:
        batch_op.drop_column("credit")
    with op.batch_alter_table("gallery_collection", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_gallery_collection_page"))
        batch_op.drop_column("page")
