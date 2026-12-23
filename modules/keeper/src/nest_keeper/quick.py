"""Several questions asked side by side, none waited for longer than a moment: a page that shows what
the sites and their servers say is never held by one that hangs.

    got = ask({"state": (key, fn), ...})     each fn() in a thread of its own, LIMIT seconds for all
    got["state"].value                       its answer; late: the last one it ever gave (None: none yet)
    got["state"].late, .at                   whether it did not answer in time; when that value came

A question still unanswered goes on by itself: its answer is kept for the next page, and it is not
asked again meanwhile. A question that fails (raises) says why in ``error``.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable, Mapping
from concurrent.futures import Future, ThreadPoolExecutor, wait
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

LIMIT = 1.5  # seconds a page waits for all it asked
MOST_KEPT = 2000  # answers kept; past it the oldest go

_pool = ThreadPoolExecutor(max_workers=32, thread_name_prefix="keeper-ask")
_lock = threading.Lock()
_asked: dict[Any, Future] = {}
_kept: dict[Any, tuple[datetime, Any]] = {}


@dataclass
class Got:
    value: Any = None
    late: bool = False
    at: datetime | None = None
    error: Exception | None = None


def _run(key: Any, fn: Callable[[], Any]) -> Any:
    try:
        value = fn()
        with _lock:
            _kept.pop(key, None)
            _kept[key] = (datetime.now(UTC), value)
            while len(_kept) > MOST_KEPT:
                _kept.pop(next(iter(_kept)))
        return value
    finally:
        with _lock:
            _asked.pop(key, None)


def _begin(key: Any, fn: Callable[[], Any]) -> Future:
    with _lock:
        going = _asked.get(key)
        if going is None:
            going = _asked[key] = _pool.submit(_run, key, fn)
        return going


def ask(questions: Mapping[str, tuple[Any, Callable[[], Any]]], limit: float | None = LIMIT) -> dict[str, Got]:
    """Every question asked at once: {name: Got}. ``questions``: name -> (what it is kept by, fn)."""
    going = {name: (key, _begin(key, fn)) for name, (key, fn) in questions.items()}
    end = None if limit is None else time.monotonic() + limit
    if going:
        wait({f for _k, f in going.values()}, timeout=None if end is None else max(0.0, end - time.monotonic()))
    out = {}
    for name, (key, f) in going.items():
        kept = _kept.get(key)
        if not f.done():
            out[name] = Got(kept[1] if kept else None, True, kept[0] if kept else None)
        elif (exc := f.exception()) is not None:
            if not isinstance(exc, Exception):
                raise exc
            out[name] = Got(kept[1] if kept else None, False, kept[0] if kept else None, exc)
        else:
            out[name] = Got(f.result(), False, datetime.now(UTC))
    return out


class Budget:
    """What is left of a page's moment, when it asks in turns."""

    def __init__(self, seconds: float = LIMIT) -> None:
        self.end = time.monotonic() + seconds

    @property
    def left(self) -> float:
        return max(0.05, self.end - time.monotonic())


def one(key: Any, fn: Callable[[], Any], limit: float | None = LIMIT) -> Got:
    return ask({"it": (key, fn)}, limit)["it"]


def forget() -> None:
    """What was kept, forgotten (the tests')."""
    with _lock:
        _kept.clear()
