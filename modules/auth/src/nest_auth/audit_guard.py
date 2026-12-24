"""The audit log only grows: the database itself refuses to change, delete or empty its rows.

Two or three triggers on ``auth_audit``, made by the migration auth_0010 and looked for at every start
(``ensure``): a later migration that copies the table (SQLite alters one so) loses them without a word.
Missing or not as they should be, they are put back and the log says so; where that fails, the
server's log and the log's page say that nothing guards it.

They stop a fault in the code and a hasty command, not whoever owns the database: that one may take
them down. SQLite and PostgreSQL have them; another engine has none (``state``: "none").
"""

from __future__ import annotations

import logging
from typing import Any

import sqlalchemy as sa

log = logging.getLogger("nest.auth")

TABLE = "auth_audit"
SAID = "the audit log is only added to"
NAME = "auth_audit_only_added"
SQLITE = {
    f"{NAME}_update": f"CREATE TRIGGER {NAME}_update BEFORE UPDATE ON {TABLE} BEGIN SELECT RAISE(ABORT, '{SAID}'); END",
    f"{NAME}_delete": f"CREATE TRIGGER {NAME}_delete BEFORE DELETE ON {TABLE} BEGIN SELECT RAISE(ABORT, '{SAID}'); END",
    # INSERT OR REPLACE takes the old row away without the delete's trigger
    f"{NAME}_replace": f"CREATE TRIGGER {NAME}_replace BEFORE INSERT ON {TABLE} "
    f"WHEN EXISTS (SELECT 1 FROM {TABLE} WHERE id = NEW.id) BEGIN SELECT RAISE(ABORT, '{SAID}'); END",
}
BODY = f"BEGIN RAISE EXCEPTION '{SAID}' USING ERRCODE = 'integrity_constraint_violation'; END"
KIND = 2 | 8 | 16 | 32  # pg_trigger.tgtype: before, delete, update, truncate; a statement's, not a row's


def missing(conn: Any) -> list[str]:
    """The triggers that are not there, or not as they should be."""
    if conn.dialect.name == "sqlite":
        there = dict(conn.execute(sa.text("SELECT name, sql FROM sqlite_master WHERE type = 'trigger' AND tbl_name = :t"),
                                  {"t": TABLE}).all())
        return [name for name, sql in SQLITE.items() if there.get(name) != sql]
    if conn.dialect.name == "postgresql":
        row = conn.execute(sa.text(
            "SELECT t.tgenabled, t.tgtype, p.prosrc FROM pg_trigger t JOIN pg_proc p ON p.oid = t.tgfoid "
            "WHERE t.tgrelid = to_regclass(:t) AND t.tgname = :n"), {"t": TABLE, "n": NAME}).first()
        enabled = row is not None and (row[0].decode() if isinstance(row[0], bytes) else row[0]) in ("O", "A")
        return [] if enabled and row[1] == KIND and row[2].strip() == BODY else [NAME]
    return []


def put(conn: Any) -> None:
    """The triggers put on, anew where they are there already."""
    take(conn)
    if conn.dialect.name == "sqlite":
        for sql in SQLITE.values():
            conn.exec_driver_sql(sql)
    elif conn.dialect.name == "postgresql":
        conn.exec_driver_sql(f"CREATE OR REPLACE FUNCTION {NAME}() RETURNS trigger LANGUAGE plpgsql AS $${BODY}$$")
        conn.exec_driver_sql(f"CREATE TRIGGER {NAME} BEFORE UPDATE OR DELETE OR TRUNCATE ON {TABLE} "
                             f"FOR EACH STATEMENT EXECUTE FUNCTION {NAME}()")


def take(conn: Any) -> None:
    """The triggers taken off: for the migration that takes the table's columns back, nothing else."""
    if conn.dialect.name == "sqlite":
        for name in SQLITE:
            conn.exec_driver_sql(f"DROP TRIGGER IF EXISTS {name}")
    elif conn.dialect.name == "postgresql":
        conn.exec_driver_sql(f"DROP TRIGGER IF EXISTS {NAME} ON {TABLE}")


def _ready(conn: Any) -> bool:
    """Whether the table is there as this code keeps it (its old rows cleaned: the migration's work)."""
    looked = sa.inspect(conn)
    return looked.has_table(TABLE) and "outcome" in {c["name"] for c in looked.get_columns(TABLE)}


def state(db: Any) -> str:
    """``ok``: the database refuses changes; ``open``: it should and does not; ``none``: this engine
    has no such guard here, or the table is not made yet."""
    with db.engine().connect() as conn:
        if conn.dialect.name not in ("sqlite", "postgresql") or not _ready(conn):
            return "none"
        return "open" if missing(conn) else "ok"


def ensure(db: Any) -> str:
    """At every start: the triggers looked for and put back if they are gone, which the log keeps.
    Never keeps the site from starting."""
    from nest_auth.audit import record  # noqa: PLC0415

    try:
        found = state(db)
        if found != "open":
            return found
        with db.engine().begin() as conn:
            if conn.dialect.name == "postgresql":  # several processes start at once: one puts them
                conn.execute(sa.text("SELECT pg_advisory_xact_lock(hashtext(:n))"), {"n": NAME})
            gone = missing(conn)
            if gone:
                put(conn)
        if gone:
            log.error("the audit log was not guarded: %s missing or changed; put back", ", ".join(gone))
            record(db, "nest", "auth.audit_guard", "audit:guard", level="danger", before="missing", after="put back")
        return state(db)
    except Exception:  # noqa: BLE001 - said loudly, here and on the log's page
        log.exception("the audit log is NOT guarded: its triggers could not be put on")
        return "open"
