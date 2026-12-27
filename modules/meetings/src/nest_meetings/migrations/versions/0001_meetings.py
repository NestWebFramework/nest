"""the meetings, and who said that they come

Revision ID: meetings_0001
Revises:
Created: 2026-12-27
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "meetings_0001"
down_revision: str | Sequence[str] | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "meetings_meeting",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("audience", sa.String(80), nullable=False),
        sa.Column("titles", sa.Text(), nullable=False),
        sa.Column("words", sa.Text(), nullable=False),
        sa.Column("starts_at", sa.DateTime(), nullable=False),
        sa.Column("ends_at", sa.DateTime(), nullable=False),
        sa.Column("place", sa.String(300), nullable=False),
        sa.Column("cancelled_at", sa.DateTime(), nullable=True),
        sa.Column("by_id", sa.Integer(), nullable=True),
        sa.Column("made_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_meetings_meeting")),
    )
    op.create_index("ix_meetings_meeting_ends_at", "meetings_meeting", ["ends_at"])
    op.create_table(
        "meetings_coming",
        sa.Column("meeting_id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("at", sa.DateTime(), nullable=False),
        sa.Column("seen_at", sa.DateTime(), nullable=True),
        sa.PrimaryKeyConstraint("meeting_id", "user_id", name=op.f("pk_meetings_coming")),
        sa.ForeignKeyConstraint(["meeting_id"], ["meetings_meeting.id"], name=op.f("fk_meetings_coming_meeting_id_meetings_meeting"), ondelete="CASCADE"),
    )
    op.create_index("ix_meetings_coming_user_id", "meetings_coming", ["user_id"])


def downgrade() -> None:
    op.drop_table("meetings_coming")
    op.drop_table("meetings_meeting")
