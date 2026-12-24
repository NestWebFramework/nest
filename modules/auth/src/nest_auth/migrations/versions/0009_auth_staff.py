"""staff accounts, the one-use link that sets a password, and account numbers never given again

Revision ID: auth_0009
Revises: auth_0008
Created: 2026-12-24
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "auth_0009"
down_revision: str | Sequence[str] | None = "auth_0008"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

KEPT = "id, email, name, password_hash, roles, active, created_at, last_login_at, via_handoff"
TABLE = """
CREATE TABLE auth_user_new (
    id INTEGER NOT NULL CONSTRAINT pk_auth_user PRIMARY KEY AUTOINCREMENT,
    email VARCHAR(254),
    name VARCHAR(120) NOT NULL,
    password_hash VARCHAR(255),
    roles VARCHAR(255) NOT NULL,
    active BOOLEAN NOT NULL,
    created_at DATETIME NOT NULL,
    last_login_at DATETIME,
    via_handoff BOOLEAN DEFAULT 0 NOT NULL,
    staff BOOLEAN DEFAULT 0 NOT NULL,
    CONSTRAINT uq_auth_user_email UNIQUE (email)
)
"""


def _known() -> int:
    """The highest account number the site has given, as far as it can tell: of the accounts there
    are, and of those the audit log and the roles' tables still name."""
    conn, found = op.get_bind(), [0]
    for column, table in (("id", "auth_user"), ("user_id", "auth_audit"), ("changed_by", "auth_role_permission"),
                          ("by", "auth_grant")):
        found.append(conn.execute(sa.select(sa.func.max(sa.column(column))).select_from(sa.table(table))).scalar() or 0)
    targets = conn.execute(sa.text("SELECT DISTINCT target FROM auth_audit WHERE target LIKE 'account:%'")).scalars()
    numbers = (t.partition(":")[2] for t in targets)
    return max(found + [int(n) for n in numbers if n.isascii() and n.isdigit() and len(n) < 10])


def _rebuild(known: int) -> None:
    """SQLite gives a table AUTOINCREMENT only as it is made: made anew and its rows copied. With
    the foreign keys on, dropping the old one would delete what hangs from it (the sessions, the
    scoped roles), and they are turned off only outside a transaction: the copy is one of its own."""
    raw = op.get_bind().connection.driver_connection
    if raw.in_transaction:
        raw.commit()
    if "staff" in {row[1] for row in raw.execute("PRAGMA table_info(auth_user)")}:
        return  # done by a run that was stopped after it
    enforced = raw.execute("PRAGMA foreign_keys").fetchone()[0]
    raw.execute("PRAGMA foreign_keys=OFF")
    try:
        raw.execute("BEGIN IMMEDIATE")
        raw.execute("DROP TABLE IF EXISTS auth_user_new")
        raw.execute(TABLE)
        raw.execute(f"INSERT INTO auth_user_new ({KEPT}) SELECT {KEPT} FROM auth_user")
        raw.execute("DROP TABLE auth_user")
        raw.execute("ALTER TABLE auth_user_new RENAME TO auth_user")
        raw.execute("DELETE FROM sqlite_sequence WHERE name IN ('auth_user', 'auth_user_new')")
        raw.execute("INSERT INTO sqlite_sequence (name, seq) VALUES ('auth_user', ?)", (known,))
        raw.commit()
    except BaseException:
        raw.rollback()
        raise
    finally:
        raw.execute(f"PRAGMA foreign_keys={'ON' if enforced else 'OFF'}")


def upgrade() -> None:
    conn, known = op.get_bind(), _known()
    if conn.dialect.name == "sqlite":
        _rebuild(known)
    else:
        op.add_column("auth_user", sa.Column("staff", sa.Boolean(), nullable=False, server_default=sa.false()))
        if conn.dialect.name == "postgresql" and known:
            seq = conn.execute(sa.text("SELECT pg_get_serial_sequence('auth_user', 'id')")).scalar()
            if seq and known > conn.execute(sa.text(f"SELECT last_value FROM {seq}")).scalar():
                conn.execute(sa.text("SELECT setval(:s, :n)"), {"s": seq, "n": known})
    if sa.inspect(conn).has_table("auth_password_link"):
        return
    op.create_table(
        "auth_password_link",
        sa.Column("id", sa.String(32), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("auth_user.id", ondelete="CASCADE"), nullable=False),
        sa.Column("secret_hash", sa.String(64), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("expires_at", sa.DateTime(), nullable=False),
        sa.Column("by", sa.Integer(), nullable=True),
        sa.UniqueConstraint("user_id", name="uq_auth_password_link_user_id"),
    )


def downgrade() -> None:
    op.drop_table("auth_password_link")
    op.drop_column("auth_user", "staff")  # (SQLite too, since 3.35; the numbers stay as they are)
