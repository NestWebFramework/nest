"""the permission matrix (a role holds a permission, over the modules' defaults) and the audit log

Revision ID: auth_0006
Revises: auth_0005
Created: 2026-12-15
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "auth_0006"
down_revision: str | Sequence[str] | None = "auth_0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "auth_role_permission",
        sa.Column("role", sa.String(60), primary_key=True),
        sa.Column("permission", sa.String(120), primary_key=True),
        sa.Column("granted", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("changed_at", sa.DateTime(), nullable=False),
        sa.Column("changed_by", sa.Integer(), nullable=True),
    )
    op.create_table(
        "auth_audit",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("at", sa.DateTime(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=True),
        sa.Column("who", sa.String(254), nullable=False, server_default=""),
        sa.Column("action", sa.String(120), nullable=False),
        sa.Column("target", sa.String(200), nullable=False, server_default=""),
        sa.Column("scope", sa.String(120), nullable=False, server_default=""),
        sa.Column("level", sa.String(12), nullable=False, server_default="write"),
        sa.Column("reason", sa.String(500), nullable=False, server_default=""),
        sa.Column("before", sa.String(2000), nullable=False, server_default=""),
        sa.Column("after", sa.String(2000), nullable=False, server_default=""),
    )
    op.create_index("ix_auth_audit_target", "auth_audit", ["target"])
    op.create_index("ix_auth_audit_at", "auth_audit", ["at"])


def downgrade() -> None:
    op.drop_index("ix_auth_audit_at", "auth_audit")
    op.drop_index("ix_auth_audit_target", "auth_audit")
    op.drop_table("auth_audit")
    op.drop_table("auth_role_permission")
