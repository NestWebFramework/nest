"""proposals, their documents' versions, their reviews

Revision ID: proposals_0001
Revises:
Created: 2026-12-26
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import mysql

revision: str = "proposals_0001"
down_revision: str | Sequence[str] | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "proposals_proposal",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("shelf", sa.String(60), nullable=False),
        sa.Column("form", sa.String(12), nullable=False),
        sa.Column("title", sa.String(200), nullable=False),
        sa.Column("author_id", sa.Integer(), nullable=False),
        sa.Column("step", sa.String(40), nullable=False),
        sa.Column("release", sa.String(80), nullable=False),
        sa.Column("topic_id", sa.Integer(), nullable=True),
        sa.Column("open", sa.Boolean(), nullable=False),
        sa.Column("open_from", sa.Integer(), nullable=False),
        sa.Column("reviews", sa.Boolean(), nullable=False),
        sa.Column("question", sa.Text(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("by_hand", sa.Boolean(), nullable=False),
        sa.Column("source", sa.String(120), nullable=True),
        sa.Column("told", sa.String(64), nullable=False),
        sa.Column("withdrawn", sa.Boolean(), nullable=False),
        sa.Column("kept_hidden", sa.Boolean(), nullable=False),
        sa.Column("answers", sa.Text().with_variant(mysql.MEDIUMTEXT(), "mysql", "mariadb"), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("published_at", sa.DateTime(), nullable=True),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_proposals_proposal")),
        sa.UniqueConstraint("topic_id", name=op.f("uq_proposals_proposal_topic_id")),
        sa.UniqueConstraint("source", name=op.f("uq_proposals_proposal_source")),
    )
    for column in ("shelf", "author_id", "step", "release", "published_at"):
        op.create_index(f"ix_proposals_proposal_{column}", "proposals_proposal", [column])
    op.create_table(
        "proposals_version",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("proposal_id", sa.Integer(), nullable=False),
        sa.Column("n", sa.Integer(), nullable=False),
        sa.Column("form", sa.String(8), nullable=False),
        sa.Column("body", sa.Text().with_variant(mysql.MEDIUMTEXT(), "mysql", "mariadb"), nullable=False),
        sa.Column("at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_proposals_version")),
        sa.UniqueConstraint("proposal_id", "n", name=op.f("uq_proposals_version_proposal_id")),
        sa.ForeignKeyConstraint(["proposal_id"], ["proposals_proposal.id"], name=op.f("fk_proposals_version_proposal_id_proposals_proposal"), ondelete="CASCADE"),
    )
    op.create_index("ix_proposals_version_proposal_id", "proposals_version", ["proposal_id"])
    op.create_table(
        "proposals_review",
        sa.Column("proposal_id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("stars", sa.Integer(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("post_id", sa.Integer(), nullable=False),
        sa.Column("at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("proposal_id", "user_id", name=op.f("pk_proposals_review")),
        sa.ForeignKeyConstraint(["proposal_id"], ["proposals_proposal.id"], name=op.f("fk_proposals_review_proposal_id_proposals_proposal"), ondelete="CASCADE"),
    )
    op.create_index("ix_proposals_review_user_id", "proposals_review", ["user_id"])
    op.create_index("ix_proposals_review_post_id", "proposals_review", ["post_id"])


def downgrade() -> None:
    for table in ("proposals_review", "proposals_version", "proposals_proposal"):
        op.drop_table(table)
