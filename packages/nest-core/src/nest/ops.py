"""Running an application for real: is it ready, and its backups.

``nest check APP``    what production needs, each item ok, a warning, or a failure
``nest backup APP``   the workspace in one archive: each SQLite database copied while
                      the site runs (SQLite's online backup), the stored files, the
                      settings. Not the .env (its secrets belong to the server, not
                      to every copy of a backup) and not the pictures media made at
                      other widths (they are made again when asked for).
``nest restore APP ARCHIVE``  back into an empty workspace (or --force over one), with
                      the application stopped.

A database on a server is in the archive when its tools are at hand: Postgres's as a
pg_dump (custom format), put back by restore with pg_restore (cleaned first, in one
transaction) into the database the application is bound to then. One whose tools are missing
(MariaDB's, or a machine without the Postgres client) is not, and the archive says so.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sqlite3
import tarfile
import tempfile
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

SKIP_DIRS = {"backups", "_sized", "__pycache__", "logs"}  # logs: the server keeps its own
SKIP_FILES = {".env"}
FORMAT = 1


@dataclass
class Finding:
    level: str  # "ok", "warn", "fail"
    text: str


@dataclass
class Report:
    findings: list[Finding] = field(default_factory=list)

    def add(self, level: str, text: str) -> None:
        self.findings.append(Finding(level, text))

    @property
    def failed(self) -> bool:
        return any(f.level == "fail" for f in self.findings)


# --- what the application is made of -------------------------------------------------


def _sqlite_files(nest: Any) -> list[Path]:
    out = []
    for provider in nest.bindings.providers():
        engine = getattr(provider.impl, "engine", None)
        if not callable(engine):
            continue
        url = engine().url
        if url.get_backend_name() == "sqlite" and url.database and url.database != ":memory:":
            out.append(Path(url.database).resolve())
    return out


def _server_databases(nest: Any) -> list[str]:
    out = []
    for provider in nest.bindings.providers():
        engine = getattr(provider.impl, "engine", None)
        if callable(engine) and engine().url.get_backend_name() != "sqlite":
            out.append(provider.name)
    return out


def _drop_extra(url: str, dump: Path) -> list[str]:
    """The tables of a database the dump does not hold, dropped before it is put back: a newer
    release made them (a world opened on it before the restore, the newer code it runs now), and
    the dump's migration marks, older, would have those migrations make them again at the next
    start ("already exists"). As it was in the backup, and migrated from there."""
    listing = subprocess.run(["pg_restore", "--list", str(dump)], capture_output=True, text=True, check=False)  # noqa: S603, S607
    if listing.returncode != 0:
        return []
    held = set(re.findall(r"\bTABLE public (\S+) ", listing.stdout))
    if not held:
        return []  # nothing read of it: nothing dropped
    from sqlalchemy import create_engine, inspect, text  # noqa: PLC0415

    engine = create_engine(url.replace("postgresql://", "postgresql+psycopg://", 1))
    dropped = []
    try:
        with engine.begin() as c:
            for table in inspect(c).get_table_names(schema="public"):
                if table not in held:
                    c.execute(text(f'DROP TABLE IF EXISTS "{table}" CASCADE'))
                    dropped.append(table)
    finally:
        engine.dispose()
    return dropped


def server_urls(nest: Any) -> dict[str, tuple[str, str]]:
    """Each database on a server the application is bound to: provider -> (backend, its URL
    with its password, as pg_dump and pg_restore are given it)."""
    out = {}
    for provider in nest.bindings.providers():
        engine = getattr(provider.impl, "engine", None)
        if not callable(engine):
            continue
        url = engine().url
        backend = url.get_backend_name()
        if backend != "sqlite":
            plain = url.set(drivername=backend)  # postgresql+psycopg -> postgresql
            out[provider.name] = (backend, plain.render_as_string(hide_password=False))
    return out


def _dump(backend: str, url: str, into: Path) -> bool:
    """A server database dumped into ``into``; False when its tool is not at hand."""
    if backend != "postgresql" or shutil.which("pg_dump") is None:
        return False
    done = subprocess.run(  # noqa: S603 - a fixed tool, the application's own database
        ["pg_dump", "--format=custom", "--no-owner", "--no-acl", "--dbname", url, "--file", str(into)],
        capture_output=True, text=True, check=False,
    )
    if done.returncode != 0:
        raise RuntimeError(f"pg_dump failed: {done.stderr.strip()[-300:]}")
    return True


def _storage_roots(nest: Any) -> list[Path]:
    return [
        Path(p.impl.root).resolve()
        for p in nest.bindings.providers()
        if isinstance(getattr(p.impl, "root", None), Path)
    ]


def _backups(workspace: Path) -> list[Path]:
    folder = workspace / "backups"
    return sorted(folder.glob("*.tar.gz")) if folder.is_dir() else []


# --- check ---------------------------------------------------------------------------


def check(nest: Any) -> Report:
    """What running ``nest`` in production needs, and what it lacks."""
    r = Report()
    env = nest.environ
    if nest.production:
        r.add("ok", "NEST_ENV=production: secure cookies, HSTS, no API docs")
    else:
        r.add("fail", "NEST_ENV is not production (cookies are not secure, the API docs are open)")
    key = env.get("NEST_SECRET_KEY", "")
    if len(key) >= 32:
        r.add("ok", "NEST_SECRET_KEY is set")
    else:
        r.add(
            "fail", "NEST_SECRET_KEY is not set (32 characters or more), in the environment or .env"
        )
    hosts = [h for h in env.get("NEST_ALLOWED_HOSTS", "").split(",") if h.strip()]
    if hosts:
        r.add("ok", f"answers only for: {', '.join(h.strip() for h in hosts)}")
    else:
        r.add("warn", "NEST_ALLOWED_HOSTS is not set: it answers whatever host it is asked for")
    if "content" in nest.module_state:
        site = str(nest.settings.get("content.site_url") or "")
        if site.startswith("https://"):
            r.add("ok", f"public address: {site}")
        else:
            r.add(
                "warn",
                "content.site_url is not an https address: the sitemap and shared links "
                "take the address of each request",
            )
    try:
        probe = nest.workspace / ".write-check"
        probe.write_text("ok")
        probe.unlink()
        r.add("ok", f"workspace {nest.workspace} is writable")
    except OSError as e:
        r.add("fail", f"workspace {nest.workspace} is not writable: {e}")
    free = shutil.disk_usage(nest.workspace).free / 2**30
    r.add("ok" if free >= 2 else "warn", f"{free:.1f} GB free beside the workspace")
    for path in _sqlite_files(nest):
        with sqlite3.connect(path) as conn:
            mode = conn.execute("PRAGMA journal_mode").fetchone()[0]
            ok = conn.execute("PRAGMA quick_check").fetchone()[0]
        r.add("ok" if mode == "wal" else "warn", f"SQLite {path.name}: journal {mode}")
        r.add("ok" if ok == "ok" else "fail", f"SQLite {path.name}: integrity {ok}")
    for name in _server_databases(nest):
        r.add("ok", f"{name}: back it up with its own tools (not in nest backup)")
    if "auth" in {u.name for u in nest.plan.units}:
        from nest_auth.sessions import list_accounts  # noqa: PLC0415

        accounts, _total = list_accounts(nest.bindings.get("nest.db"), limit=10000)
        admins = sum(1 for a in accounts if "admin" in a.roles and getattr(a, "active", True))
        r.add(
            "ok" if admins else "warn",
            f"{admins} administrator account(s)"
            + ("" if admins else ": nest auth create-user APP EMAIL --role admin"),
        )
    found = _backups(nest.workspace)
    if not found:
        r.add("warn", "no backup yet (nest backup APP; run it daily, keep copies off this server)")
    else:
        age = (datetime.now() - datetime.fromtimestamp(found[-1].stat().st_mtime)).days
        r.add("ok" if age <= 2 else "warn", f"last backup {found[-1].name}, {age} day(s) ago")
    return r


# --- backup ----------------------------------------------------------------------------


def _skip(path: Path, databases: set[Path]) -> bool:
    if path.name in SKIP_FILES or any(part in SKIP_DIRS for part in path.parts):
        return True
    if path.name.endswith(("-wal", "-shm", "-journal")):  # in the database's copy already
        return True
    return path.name.startswith(".upload-")


def _is_sqlite(path: Path) -> bool:
    try:
        with path.open("rb") as f:
            return f.read(16) == b"SQLite format 3\x00"
    except OSError:
        return False


def backup(nest: Any, target: Path | None = None, keep: int = 0) -> Path:
    """The workspace in one archive; returns where it is."""
    workspace = nest.workspace.resolve()
    folder = (target or workspace / "backups").expanduser().resolve()
    folder.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y%m%d-%H%M%S")
    archive = folder / f"{nest.name}-{stamp}.tar.gz"
    # every SQLite file of the workspace (the bound database, the search index...)
    databases = set(_sqlite_files(nest)) | {
        p.resolve()
        for p in workspace.rglob("*")
        if p.is_file() and not _skip(p.relative_to(workspace), set()) and _is_sqlite(p)
    }
    outside = [r for r in _storage_roots(nest) if not r.is_relative_to(workspace)]
    meta = {
        "format": FORMAT,
        "application": nest.name,
        "made": stamp,
        "databases": [
            str(d.relative_to(workspace)) for d in databases if d.is_relative_to(workspace)
        ],
        "storage_outside": [str(r) for r in outside],
        "not_included": [".env", "media/_sized"],
        "server_databases": [],
    }
    partial = archive.with_suffix(".partial")
    with tempfile.TemporaryDirectory() as tmp, tarfile.open(partial, "w:gz") as tar:
        for db in databases:  # a consistent copy, taken while the site runs
            copy = Path(tmp) / db.name
            with sqlite3.connect(db) as source, sqlite3.connect(copy) as dest:
                source.backup(dest)
            name = (
                db.relative_to(workspace) if db.is_relative_to(workspace) else Path("_db") / db.name
            )
            tar.add(copy, arcname=f"workspace/{name}")
        for root in [workspace, *outside]:
            prefix = "workspace" if root == workspace else f"_storage/{outside.index(root)}"
            for path in sorted(root.rglob("*")):
                rel = path.relative_to(root)
                if path.resolve() in databases:
                    continue  # its consistent copy is in already
                if path.is_file() and not path.is_symlink() and not _skip(rel, databases):
                    if path.resolve().is_relative_to(folder):
                        continue  # the backups themselves
                    tar.add(path, arcname=f"{prefix}/{rel}")
        for name, (backend, url) in server_urls(nest).items():  # Postgres: its dump
            dump = Path(tmp) / f"{name}.dump"
            if _dump(backend, url, dump):
                tar.add(dump, arcname=f"_databases/{name}.dump")
                meta["server_databases"].append({"provider": name, "backend": backend, "file": f"_databases/{name}.dump"})
            else:
                meta["not_included"].append(f"{name} (its tools are not here)")
        info = Path(tmp) / "backup.json"
        info.write_text(json.dumps(meta, indent=2), encoding="utf-8")
        tar.add(info, arcname="backup.json")
    os.replace(partial, archive)
    if keep > 0:
        mine = sorted(folder.glob(f"{nest.name}-*.tar.gz"))
        for old in mine[:-keep]:
            old.unlink()
    return archive


# --- restore ---------------------------------------------------------------------------


class RestoreError(Exception):
    pass


def sqlite_into_server(nest: Any, sqlite_path: Path, *, batch: int = 2000) -> dict[str, int]:
    """A SQLite database (a world's, restored from its archive) copied into the server database the
    application is bound to now (PostgreSQL): every module's schema made there first (its migrations),
    then every table's rows in the order of their foreign keys, the target's rows put by migrations
    replaced, its id sequences set past the ids given there. The tables' own triggers (an audit log's,
    which refuse a change) are off meanwhile and on again as they were, in the same transaction: the
    copy is whole and guarded, or nothing is changed. Returns each table's rows copied."""
    import sqlalchemy as sa  # noqa: PLC0415
    from nest_db import migrate  # noqa: PLC0415

    db = nest.bindings.get("nest.db")
    target = db.engine()
    if target.url.get_backend_name() != "postgresql":
        raise RestoreError("the application is not bound to a PostgreSQL database")
    for m in migrate.discover(nest.plan):  # the schema, as the release has it
        migrate.upgrade(db, m)
    source = sa.create_engine(f"sqlite:///{sqlite_path}")
    there = sa.MetaData()
    there.reflect(bind=target)
    here = sa.MetaData()
    here.reflect(bind=source)
    skip = lambda name: name.endswith("alembic_version") or name.startswith("sqlite_")  # noqa: E731
    tables = [t for t in there.sorted_tables if t.name in here.tables and not skip(t.name)]
    copied: dict[str, int] = {}
    with target.begin() as dst, source.connect() as src:
        guards = _triggers_off(dst, [t.name for t in tables])
        for t in reversed(tables):  # what migrations put there, away (children before parents)
            dst.execute(t.delete())
        for t in tables:
            cols = [c.name for c in t.columns if c.name in here.tables[t.name].columns]
            flags = {c.name for c in t.columns if isinstance(c.type, sa.Boolean)}
            n = 0
            result = src.execute(sa.select(*[here.tables[t.name].c[c] for c in cols]))
            while rows := result.fetchmany(batch):
                dst.execute(t.insert(), [
                    {c: (bool(v) if c in flags and v is not None else v) for c, v in zip(cols, row, strict=True)}
                    for row in rows
                ])
                n += len(rows)
            copied[t.name] = n
        # its serial ids: the next one after the last copied, or after the last one ever given where the
        # table remembers it (AUTOINCREMENT: an account's number is never given again)
        given = dict(src.execute(sa.text("select name, seq from sqlite_sequence")).all()) if src.execute(
            sa.text("select 1 from sqlite_master where name = 'sqlite_sequence'")).first() else {}
        for t in tables:
            for c in t.primary_key.columns:
                if isinstance(c.type, sa.Integer) and c.autoincrement in (True, "auto"):
                    seq = dst.execute(sa.text("select pg_get_serial_sequence(:t, :c)"), {"t": t.name, "c": c.name}).scalar()
                    if seq:
                        dst.execute(sa.text(f'select setval(:s, greatest(coalesce((select max("{c.name}") from "{t.name}"), 0), :given) + 1, false)'),
                                    {"s": seq, "given": int(given.get(t.name) or 0)})
        for table, trigger, how in guards:
            dst.exec_driver_sql(f'ALTER TABLE "{table}" ENABLE {how}TRIGGER "{trigger}"')
    return copied


def _triggers_off(conn: Any, tables: list[str]) -> list[tuple[str, str, str]]:
    """The tables' own triggers (not the foreign keys') turned off; what turns each on again as it was."""
    import sqlalchemy as sa  # noqa: PLC0415

    how = {"O": "", "A": "ALWAYS ", "R": "REPLICA "}
    found = conn.execute(sa.text(
        "select c.relname, t.tgname, t.tgenabled::text from pg_trigger t join pg_class c on c.oid = t.tgrelid "
        "where not t.tgisinternal and c.relname = any(:t) and c.relnamespace = current_schema()::regnamespace"), {"t": tables}).all()
    on = [(table, trigger, how[state]) for table, trigger, state in found if state in how]
    for table, trigger, _how in on:
        conn.exec_driver_sql(f'ALTER TABLE "{table}" DISABLE TRIGGER "{trigger}"')
    return on


def restore(
    app: str,
    archive: Path,
    workspace: Path,
    *,
    force: bool = False,
    urls: dict[str, tuple[str, str]] | None = None,
) -> dict[str, Any]:
    """An archive back into ``workspace`` (the application stopped), and its server databases
    into those the application is bound to now (``urls``: server_urls). Returns its
    backup.json, with what was put back where (``restored_databases``)."""
    with tarfile.open(archive, "r:gz") as tar:
        try:
            meta = json.load(tar.extractfile("backup.json"))  # type: ignore[arg-type]
        except KeyError:
            raise RestoreError(f"{archive.name} is not a nest backup (no backup.json)") from None
        if meta.get("application") != app:
            raise RestoreError(
                f"{archive.name} is a backup of {meta.get('application')!r}, not {app!r}"
            )
        data = workspace / "data"
        if data.exists() and any(data.iterdir()) and not force:
            raise RestoreError(
                f"{workspace} already holds data; stop the application and use --force"
            )
        members = []
        for m in tar.getmembers():
            if not m.name.startswith("workspace/") or not (m.isfile() or m.isdir()):
                continue
            m.name = m.name.removeprefix("workspace/")
            members.append(m)
        workspace.mkdir(parents=True, exist_ok=True)
        for db in meta.get("databases", []):  # a stale WAL must not be replayed over the copy
            for suffix in ("-wal", "-shm"):
                (workspace / (db + suffix)).unlink(missing_ok=True)
        tar.extractall(workspace, members=members, filter="data")
        meta["restored_databases"] = []
        for db in meta.get("server_databases", []):
            target = (urls or {}).get(db["provider"])
            if target is None or target[0] != db.get("backend"):
                meta["not_included"] = [*meta.get("not_included", []), f"{db['provider']} (not bound here)"]
                continue
            if shutil.which("pg_restore") is None:
                raise RestoreError("the backup holds a Postgres database, and pg_restore is not here")
            with tempfile.TemporaryDirectory() as tmp:
                member = tar.getmember(db["file"])
                member.name = Path(db["file"]).name
                tar.extract(member, tmp, filter="data")
                _drop_extra(target[1], Path(tmp) / member.name)  # put back as it was: no table it did not hold
                done = subprocess.run(  # noqa: S603 - a fixed tool, the application's own database
                    ["pg_restore", "--clean", "--if-exists", "--no-owner", "--no-acl",
                     "--single-transaction", "--dbname", target[1], str(Path(tmp) / member.name)],
                    capture_output=True, text=True, check=False,
                )
            if done.returncode != 0:
                raise RestoreError(f"pg_restore failed: {done.stderr.strip()[-300:]}")
            meta["restored_databases"].append(db["provider"])
    return meta
