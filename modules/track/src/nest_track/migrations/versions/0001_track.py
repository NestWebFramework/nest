"""the steps of a thing, its supporters, tags, duplicates, links

Revision ID: track_0001
Revises:
Created: 2026-12-26
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "track_0001"
down_revision: str | Sequence[str] | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _thing() -> list[sa.Column]:
    return [sa.Column("kind", sa.String(40), nullable=False), sa.Column("item", sa.Integer(), nullable=False)]


def upgrade() -> None:
    op.create_table(
        "track_step",
        sa.Column("id", sa.Integer(), nullable=False),
        *_thing(),
        sa.Column("step", sa.String(40), nullable=False),
        sa.Column("at", sa.DateTime(), nullable=False),
        sa.Column("by_id", sa.Integer(), nullable=True),
        sa.Column("note", sa.Text(), nullable=False),
        sa.Column("version", sa.String(80), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_track_step")),
    )
    op.create_index("ix_track_step_kind", "track_step", ["kind"])
    op.create_index("ix_track_step_item", "track_step", ["item"])
    op.create_table(
        "track_support",
        *_thing(),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("kind", "item", "user_id", name=op.f("pk_track_support")),
    )
    op.create_index("ix_track_support_user_id", "track_support", ["user_id"])
    op.create_table(
        "track_tag",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("kind", sa.String(40), nullable=False),
        sa.Column("scope", sa.String(120), nullable=False),
        sa.Column("titles", sa.Text(), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_track_tag")),
    )
    op.create_index("ix_track_tag_kind", "track_tag", ["kind"])
    op.create_index("ix_track_tag_scope", "track_tag", ["scope"])
    op.create_table(
        "track_tagged",
        *_thing(),
        sa.Column("tag_id", sa.Integer(), nullable=False),
        sa.PrimaryKeyConstraint("kind", "item", "tag_id", name=op.f("pk_track_tagged")),
        sa.ForeignKeyConstraint(["tag_id"], ["track_tag.id"], name=op.f("fk_track_tagged_tag_id_track_tag"), ondelete="CASCADE"),
    )
    op.create_index("ix_track_tagged_tag_id", "track_tagged", ["tag_id"])
    op.create_table(
        "track_joined",
        *_thing(),
        sa.Column("into_item", sa.Integer(), nullable=False),
        sa.Column("at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("kind", "item", name=op.f("pk_track_joined")),
    )
    op.create_index("ix_track_joined_into_item", "track_joined", ["into_item"])
    op.create_table(
        "track_link",
        *_thing(),
        sa.Column("other", sa.Integer(), nullable=False),
        sa.PrimaryKeyConstraint("kind", "item", "other", name=op.f("pk_track_link")),
    )
    op.create_index("ix_track_link_other", "track_link", ["other"])


def downgrade() -> None:
    for table in ("track_link", "track_joined", "track_tagged", "track_tag", "track_support", "track_step"):
        op.drop_table(table)
