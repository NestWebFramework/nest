"""issues: members' reports, their notes, the errors caught

Revision ID: issues_0001
Revises:
Created: 2026-11-30 15:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "issues_0001"
down_revision: str | Sequence[str] | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "issues_issue",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("kind", sa.String(length=40), nullable=False, server_default=""),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("context", sa.Text(), nullable=False, server_default="{}"),
        sa.Column("page", sa.String(length=300), nullable=False, server_default=""),
        sa.Column("version", sa.String(length=80), nullable=False, server_default=""),
        sa.Column("user_id", sa.Integer(), nullable=True),
        sa.Column("user_name", sa.String(length=120), nullable=False, server_default=""),
        sa.Column("address", sa.String(length=64), nullable=False, server_default=""),
        sa.Column("status", sa.String(length=16), nullable=False, server_default="new"),
        sa.Column("fixed_in", sa.String(length=80), nullable=False, server_default=""),
        sa.Column("duplicate_of", sa.Integer(), nullable=True),
        sa.Column("github", sa.String(length=300), nullable=False, server_default=""),
        sa.Column("screenshot_key", sa.String(length=300), nullable=False, server_default=""),
        sa.Column("screenshot_kind", sa.String(length=40), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.Column("answered_at", sa.DateTime(), nullable=True),
        sa.Column("seen_at", sa.DateTime(), nullable=True),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_issues_issue")),
    )
    with op.batch_alter_table("issues_issue", schema=None) as batch_op:
        for column in ("user_id", "address", "status", "created_at", "updated_at"):
            batch_op.create_index(batch_op.f(f"ix_issues_issue_{column}"), [column], unique=False)
    op.create_table(
        "issues_note",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("issue_id", sa.Integer(), nullable=False),
        sa.Column("staff", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("internal", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("name", sa.String(length=120), nullable=False, server_default=""),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(
            ["issue_id"],
            ["issues_issue.id"],
            name=op.f("fk_issues_note_issue_id_issues_issue"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_issues_note")),
    )
    with op.batch_alter_table("issues_note", schema=None) as batch_op:
        batch_op.create_index(batch_op.f("ix_issues_note_issue_id"), ["issue_id"], unique=False)
    op.create_table(
        "issues_error",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("fingerprint", sa.String(length=64), nullable=False),
        sa.Column("source", sa.String(length=16), nullable=False, server_default="server"),
        sa.Column("kind", sa.String(length=120), nullable=False, server_default=""),
        sa.Column("message", sa.String(length=500), nullable=False, server_default=""),
        sa.Column("location", sa.String(length=300), nullable=False, server_default=""),
        sa.Column("count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("versions", sa.Text(), nullable=False, server_default="[]"),
        sa.Column("samples", sa.Text(), nullable=False, server_default="[]"),
        sa.Column("status", sa.String(length=16), nullable=False, server_default="open"),
        sa.Column("fixed_in", sa.String(length=80), nullable=False, server_default=""),
        sa.Column("github", sa.String(length=300), nullable=False, server_default=""),
        sa.Column("first_at", sa.DateTime(), nullable=False),
        sa.Column("last_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_issues_error")),
        sa.UniqueConstraint("fingerprint", name=op.f("uq_issues_error_fingerprint")),
    )
    with op.batch_alter_table("issues_error", schema=None) as batch_op:
        for column in ("status", "last_at", "updated_at"):
            batch_op.create_index(batch_op.f(f"ix_issues_error_{column}"), [column], unique=False)


def downgrade() -> None:
    op.drop_table("issues_note")
    op.drop_table("issues_error")
    op.drop_table("issues_issue")
