"""the audit log completed (the account, the outcome, the seal to come), its words apart, and guarded

Revision ID: auth_0010
Revises: auth_0009
Created: 2026-12-24
"""

import re
import secrets
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "auth_0010"
down_revision: str | Sequence[str] | None = "auth_0009"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

NEW = [
    ("account", sa.Integer(), None),
    ("outcome", sa.String(12), "done"),
    ("judged", sa.String(40), ""),
    ("of_id", sa.Integer(), None),
    ("source", sa.String(60), ""),
    ("words_print", sa.String(64), ""),
    ("prev_seal", sa.String(64), ""),
    ("seal", sa.String(64), ""),
]
INDEXES = {"ix_auth_audit_account": "account", "ix_auth_audit_user": "user_id", "ix_auth_audit_action": "action",
           "ix_auth_audit_of": "of_id"}
# what a member wrote, quoted in "before" with whose it was: "Ana (account:12): the text"
# (nothing after it: a writing of pictures alone; the name goes all the same)
QUOTED = re.compile(r"\A[^\n]{0,200}\(account:(\d{1,9})\):(.*)\Z", re.DOTALL)


def _clean() -> None:
    """The rows of before, cleaned once, while they still can be: emails, and what members wrote, which
    goes to the table it can be erased from. A name written in "who" of an account goes too: it is looked up."""
    from nest_auth.audit import fingerprint, without_email  # noqa: PLC0415

    conn = op.get_bind()
    texts = ("who", "target", "scope", "reason", "before", "after")
    t = sa.table("auth_audit", *(sa.column(c) for c in ("id", "user_id", "account", "words_print", *texts)))
    words = sa.table("auth_audit_words", *(sa.column(c) for c in ("audit_id", "account", "salt", "before", "after")))
    accounts = set(conn.execute(sa.text("SELECT id FROM auth_user")).scalars())
    last = 0
    while rows := conn.execute(sa.select(t).where(t.c.id > last).order_by(t.c.id).limit(500)).mappings().all():
        last = rows[-1]["id"]
        for r in rows:
            new = {c: without_email(r[c]) for c in texts}
            if r["user_id"] in accounts:
                new["who"] = ""
            elif r["user_id"] is not None and new["who"] == "(email)":
                new["who"] = ""  # (gone: shown by its number)
            kind, _, number = new["target"].partition(":")
            if kind == "account" and number.isascii() and number.isdigit() and len(number) < 10:
                new["account"] = int(number)
            if quoted := QUOTED.match(new["before"]):
                new["account"], text, salt = int(quoted[1]), quoted[2].strip(), secrets.token_hex(16)
                new["before"] = ""
                conn.execute(words.delete().where(words.c.audit_id == r["id"]))
                if text:
                    new["words_print"] = fingerprint(salt, text, "")
                    if new["account"] in accounts:  # (of an account gone: nothing would ever erase them)
                        conn.execute(words.insert().values(audit_id=r["id"], account=new["account"], salt=salt, before=text, after=""))
            if any(r[c] != v for c, v in new.items()):
                conn.execute(t.update().where(t.c.id == r["id"]).values(**new))


def upgrade() -> None:
    from nest_auth import audit_guard  # noqa: PLC0415 - the triggers as this code wants them: it looks at every start

    conn = op.get_bind()
    looked = sa.inspect(conn)
    audit_guard.take(conn)  # (what follows changes rows; a run stopped half way on SQLite comes here again)
    there = {c["name"] for c in looked.get_columns("auth_audit")}
    for name, kind, default in NEW:
        if name not in there:
            op.add_column("auth_audit", sa.Column(name, kind, nullable=default is None, server_default=default))
    indexed = {i["name"] for i in looked.get_indexes("auth_audit")}
    for name, column in INDEXES.items():
        if name not in indexed:
            op.create_index(name, "auth_audit", [column])
    if not looked.has_table("auth_audit_words"):
        op.create_table(
            "auth_audit_words",
            sa.Column("audit_id", sa.Integer(), primary_key=True, autoincrement=False),
            sa.Column("account", sa.Integer(), nullable=True),
            sa.Column("salt", sa.String(32), nullable=False),
            sa.Column("before", sa.Text(), nullable=False),
            sa.Column("after", sa.Text(), nullable=False),
        )
        op.create_index("ix_auth_audit_words_account", "auth_audit_words", ["account"])
    _clean()
    audit_guard.put(conn)


def downgrade() -> None:
    from nest_auth import audit_guard  # noqa: PLC0415

    conn = op.get_bind()
    audit_guard.take(conn)
    if conn.dialect.name == "postgresql":
        op.execute(f"DROP FUNCTION IF EXISTS {audit_guard.NAME}()")
    op.drop_index("ix_auth_audit_words_account", "auth_audit_words")
    op.drop_table("auth_audit_words")  # (what was moved there is gone: it was not to be kept in the log)
    for name in INDEXES:
        op.drop_index(name, "auth_audit")
    for name, _kind, _default in reversed(NEW):
        op.drop_column("auth_audit", name)
