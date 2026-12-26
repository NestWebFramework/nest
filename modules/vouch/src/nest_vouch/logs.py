"""Keeps the notes out of the access log: what follows ? in this module's addresses is left out of
its lines (a note is good once and for a minute, but no log is the place for it)."""

from __future__ import annotations

import logging
from typing import Any

HELD = ("/ask", "/back", "/start/")


class NoNotes(logging.Filter):
    def __init__(self) -> None:
        super().__init__()
        self.bases: set[str] = set()

    def filter(self, record: logging.LogRecord) -> bool:
        args: Any = record.args
        if isinstance(args, tuple) and len(args) >= 3 and isinstance(args[2], str) and "?" in args[2]:
            path = args[2].split("?", 1)[0]
            # (anywhere in the path: a language's prefix may stand before the module's address)
            if any(f"{base}{held}" in f"{path}" for base in self.bases for held in HELD):
                record.args = (*args[:2], f"{path}?...", *args[3:])
        return True


_filter = NoNotes()  # (the server's log is the process's, whatever applications it holds)


def keep_out(base: str) -> None:
    _filter.bases.add(base)
    logging.getLogger("uvicorn.access").addFilter(_filter)  # (once, however often it is added)
