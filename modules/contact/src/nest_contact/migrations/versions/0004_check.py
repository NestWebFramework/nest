"""contact: the check of the form, the messages to look at first, the mails of a day

Revision ID: contact_0004
Revises: contact_0003
Created: 2026-12-26 15:30:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "contact_0004"
down_revision: str | Sequence[str] | None = "contact_0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("contact_message", schema=None) as batch_op:
        batch_op.add_column(sa.Column("near", sa.String(length=64), nullable=False, server_default=""))
        batch_op.add_column(sa.Column("why", sa.String(length=100), nullable=False, server_default=""))
        batch_op.add_column(sa.Column("mail", sa.String(length=8), nullable=False, server_default=""))
        batch_op.create_index(batch_op.f("ix_contact_message_near"), ["near"], unique=False)
    op.create_table(
        "contact_spent",
        sa.Column("key", sa.String(length=64), nullable=False),
        sa.Column("until", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("key", name=op.f("pk_contact_spent")),
    )
    with op.batch_alter_table("contact_spent", schema=None) as batch_op:
        batch_op.create_index(batch_op.f("ix_contact_spent_until"), ["until"], unique=False)
    op.create_table(
        "contact_mail_place",
        sa.Column("place", sa.Integer(), autoincrement=False, nullable=False),
        sa.Column("at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("place", name=op.f("pk_contact_mail_place")),
    )


def downgrade() -> None:
    op.drop_table("contact_mail_place")
    op.drop_table("contact_spent")
    with op.batch_alter_table("contact_message", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_contact_message_near"))
        batch_op.drop_column("mail")
        batch_op.drop_column("why")
        batch_op.drop_column("near")
