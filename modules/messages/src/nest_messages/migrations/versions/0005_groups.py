"""groups: members who write together (a head, members, invitations, one conversation)

Revision ID: messages_0005
Revises: messages_0004
Created: 2026-12-21
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "messages_0005"
down_revision: str | Sequence[str] | None = "messages_0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "messages_group",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("scope", sa.String(length=80), nullable=False),
        sa.Column("kind", sa.String(length=20), nullable=False),
        sa.Column("key", sa.String(length=60), nullable=False),
        sa.Column("name", sa.String(length=80), nullable=False),
        sa.Column("head_id", sa.Integer(), nullable=False),
        sa.Column("conversation_id", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_messages_group")),
    )
    with op.batch_alter_table("messages_group") as b:
        b.create_index(b.f("ix_messages_group_scope"), ["scope"], unique=False)
        b.create_index(b.f("ix_messages_group_head_id"), ["head_id"], unique=False)
    for table in ("messages_group_member", "messages_group_invite"):
        extra = ([sa.Column("joined_at", sa.DateTime(), nullable=False)] if table.endswith("member") else
                 [sa.Column("asked", sa.Boolean(), nullable=False), sa.Column("created_at", sa.DateTime(), nullable=False)])
        op.create_table(
            table,
            sa.Column("group_id", sa.Integer(), nullable=False),
            sa.Column("user_id", sa.Integer(), nullable=False),
            sa.Column("name", sa.String(length=120), nullable=False),
            *extra,
            sa.ForeignKeyConstraint(["group_id"], ["messages_group.id"], name=op.f(f"fk_{table}_group_id_messages_group"),
                                    ondelete="CASCADE"),
            sa.PrimaryKeyConstraint("group_id", "user_id", name=op.f(f"pk_{table}")),
        )
        with op.batch_alter_table(table) as b:
            b.create_index(b.f(f"ix_{table}_user_id"), ["user_id"], unique=False)


def downgrade() -> None:
    op.drop_table("messages_group_invite")
    op.drop_table("messages_group_member")
    op.drop_table("messages_group")
