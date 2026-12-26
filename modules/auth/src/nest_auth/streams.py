"""The live pages of a sign-in that ended: shut, not left to run.

An event stream (``/_nest/events``) asks who is there once, as it opens; it would go on telling a device signed out
since what happens in the account. So each process remembers which session opened which of its streams, asks the
database every ``LOOK`` seconds which of them have ended (signed out here or in another process, expired, the account
barred or gone: one question for all), and closes theirs. The page asks again, and is refused.
"""

from __future__ import annotations

import asyncio
import contextlib
from collections import defaultdict
from collections.abc import Iterable
from typing import Any

from starlette.types import ASGIApp, Message, Receive, Scope, Send

PATH = "/_nest/events"
LOOK = 10.0  # seconds between two looks


class Streams:
    """The open streams of this process, by the id of the session that opened each (never its token)."""

    def __init__(self) -> None:
        self.open: dict[str, set[asyncio.Event]] = defaultdict(set)

    async def run(self, session: str, app: ASGIApp, scope: Scope, receive: Receive, send: Send) -> None:
        """The stream answered by ``app``, until it ends or its session does."""
        over, begun = asyncio.Event(), False

        async def sending(message: Message) -> None:
            nonlocal begun
            begun = begun or message["type"] == "http.response.start"
            await send(message)

        self.open[session].add(over)
        answer = asyncio.ensure_future(app(scope, receive, sending))
        ended = asyncio.ensure_future(over.wait())
        try:
            await asyncio.wait({answer, ended}, return_when=asyncio.FIRST_COMPLETED)
            if answer.done():
                return answer.result()  # (its error, if it failed)
            await _stopped(answer)
            if begun:  # ended as an answer ends, not as a connection lost
                with contextlib.suppress(OSError):
                    await send({"type": "http.response.body", "body": b"", "more_body": False})
        finally:
            ended.cancel()
            theirs = self.open.get(session)
            if theirs is not None:
                theirs.discard(over)
                if not theirs:
                    del self.open[session]
            await _stopped(answer)

    def close(self, sessions: Iterable[str]) -> None:
        """The streams of these sessions end (on the loop's thread)."""
        for session in sessions:
            for over in list(self.open.get(session, ())):
                over.set()


async def _stopped(task: asyncio.Future[Any]) -> None:
    if not task.done():
        task.cancel()
        await asyncio.wait({task})
    if not task.cancelled():
        task.exception()  # (looked at: nothing left to say of a stream that ended)
