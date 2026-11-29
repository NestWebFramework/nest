"""contact: photos sent with a message, and the writer's consent to publish them

Revision ID: contact_0002
Revises: contact_0001
Created: 2026-11-29 22:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "contact_0002"
down_revision: str | Sequence[str] | None = "contact_0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("contact_message", schema=None) as batch_op:
        batch_op.add_column(sa.Column("consent", sa.Boolean(), nullable=False, server_default=sa.false()))
    op.create_table(
        "contact_photo",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("message_id", sa.Integer(), nullable=False),
        sa.Column("key", sa.String(length=300), nullable=False),
        sa.Column("kind", sa.String(length=40), nullable=False),
        sa.Column("size", sa.Integer(), nullable=False),
        sa.Column("width", sa.Integer(), nullable=False),
        sa.Column("height", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("published_key", sa.String(length=500), nullable=False),
        sa.Column("published_url", sa.String(length=500), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["message_id"], ["contact_message.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    with op.batch_alter_table("contact_photo", schema=None) as batch_op:
        batch_op.create_index(batch_op.f("ix_contact_photo_message_id"), ["message_id"], unique=False)
        batch_op.create_index(batch_op.f("ix_contact_photo_status"), ["status"], unique=False)


def downgrade() -> None:
    with op.batch_alter_table("contact_photo", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_contact_photo_status"))
        batch_op.drop_index(batch_op.f("ix_contact_photo_message_id"))
    op.drop_table("contact_photo")
    with op.batch_alter_table("contact_message", schema=None) as batch_op:
        batch_op.drop_column("consent")
