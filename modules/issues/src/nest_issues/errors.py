"""The errors nobody reports: the server's, caught from its log, and the pages', posted.

The server's: a logging handler at ERROR takes the records that carry an exception, names
where it happened (the innermost frame in the site's own code, not the framework's) and puts
it in a queue; a thread writes the queue into the error groups, so a request that failed is
never kept waiting on the database, and an error while writing is never caught again.
The pages': a small JSON endpoint (web.py) their scripts post window errors to, limited per
address; the same groups, source "client".
"""

from __future__ import annotations

import logging
import queue
import threading
import time
import traceback
from typing import Any

FRAMEWORK = (
    "/asyncio/",
    "/concurrent/",
    "/threading.py",
    "/starlette/",
    "/fastapi/",
    "/anyio/",
    "/uvicorn/",
    "/sqlalchemy/",
    "/pydantic/",
    "/logging/",
    "/contextlib.py",
    "/runpy.py",
    "/site-packages/_pytest/",
)


def where(tb: Any) -> tuple[str, list[str]]:
    """The frame an exception happened in, in the site's own code (``path:function``, no line
    number: lines move between versions), and the last frames as text for a sample."""
    frames = traceback.extract_tb(tb) if tb is not None else []
    own = [
        f for f in frames if not any(part in f.filename.replace("\\", "/") for part in FRAMEWORK)
    ]
    pick = (own or frames)[-1] if frames else None
    location = ""
    if pick is not None:
        path = pick.filename.replace("\\", "/")
        for anchor in ("/site-packages/", "/src/", "/modules/", "/applications/"):
            if anchor in path:
                path = path.rsplit(anchor, 1)[1]
                break
        location = f"{path}:{pick.name}"
    shown = [f"{f.filename.rsplit('/', 1)[-1]}:{f.lineno} in {f.name}" for f in frames[-6:]]
    return location, shown


class Catcher(logging.Handler):
    """The server's errors, from its log, into the error groups (through a queue and a thread)."""

    def __init__(self, write: Any, version: str = "", size: int = 500) -> None:
        super().__init__(logging.ERROR)
        self.write, self.version = write, version
        self.items: queue.Queue[dict[str, Any]] = queue.Queue(maxsize=size)
        self.local = threading.local()
        self.thread: threading.Thread | None = None
        self.running = False

    def emit(self, record: logging.LogRecord) -> None:
        if getattr(self.local, "writing", False) or record.name.startswith(
            ("nest.issues", "sqlalchemy")
        ):
            return
        exc = record.exc_info[1] if record.exc_info else None
        if exc is None:
            return
        try:
            location, frames = where(record.exc_info[2])
            item = {
                "source": "server",
                "kind": type(exc).__name__,
                "message": str(exc)[:500],
                "location": location,
                "version": self.version,
                "sample": {
                    "logger": record.name,
                    "said": record.getMessage()[:300],
                    "frames": frames,
                },
            }
            self.items.put_nowait(item)
        except queue.Full:
            pass  # a flood: the groups already know of it
        except Exception:  # noqa: BLE001 - a log handler never raises
            pass

    def flush(self) -> None:
        """Whatever waits in the queue, written now (the thread does it; tests and shutdown call it)."""
        while True:
            try:
                item = self.items.get_nowait()
            except queue.Empty:
                return
            self.local.writing = True
            try:
                self.write(**item)
            except Exception:  # noqa: BLE001 - never caught again, never raised into the site
                pass
            finally:
                self.local.writing = False

    def start(self) -> None:
        self.running = True

        def run() -> None:
            while self.running:
                self.flush()
                time.sleep(1)

        self.thread = threading.Thread(target=run, name="nest-issues-errors", daemon=True)
        self.thread.start()

    def stop(self) -> None:
        self.running = False
        self.flush()


class Limit:
    """At most ``n`` in a minute per key (an address's posted errors)."""

    def __init__(self) -> None:
        self.seen: dict[str, tuple[int, float]] = {}
        self.lock = threading.Lock()

    def allow(self, key: str, n: int) -> bool:
        now = time.monotonic()
        with self.lock:
            if len(self.seen) > 10000:
                self.seen = {k: v for k, v in self.seen.items() if now - v[1] < 60}
            count, since = self.seen.get(key, (0, now))
            if now - since > 60:
                count, since = 0, now
            if count >= n:
                return False
            self.seen[key] = (count + 1, since)
            return True
