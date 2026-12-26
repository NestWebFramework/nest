"""An event stream ends with the sign-in that opened it: signed out from another device, a page left open there tells
nothing more, and may not begin again; the others' go on."""

import asyncio
import textwrap

import pytest
from nest_auth import close_other_sessions, create_keyless, token_id
from nest_auth.models import User
from nest_auth.sessions import ended_among, open_session
from nest_auth.web import COOKIE
from sqlalchemy import update

from nest import create_app

APP = """
module: {name: club, id: test.app.club, type: application, version: 0.1.0}
application: {title: Club, port: 8000, theme: base, languages: [en]}
modules:
  - {name: auth, route: /account, core: true}
bind:
  nest.db: {providers: [db-sqlite]}
"""


@pytest.fixture
def club(tmp_path):
    (tmp_path / "club").mkdir()
    (tmp_path / "club/module.yml").write_text(textwrap.dedent(APP), encoding="utf-8")
    app = create_app(tmp_path / "club", environ={"NEST_APP_WORKSPACE": str(tmp_path / "ws")})
    app.state.nest.broker.register("t", "test", authorize=lambda request: request.state.user is not None)
    app.state.nest.broker.register("all", "test", public=True)
    return app


class Page:
    """A browser following a topic, spoken to as a server speaks to the application."""

    def __init__(self, app, token="", topic="t"):
        self.got, self.ended, self.status = "", False, None
        cookie = [(b"cookie", f"{COOKIE}={token}".encode())] if token else []
        scope = {"type": "http", "asgi": {"version": "3.0", "spec_version": "2.3"}, "http_version": "1.1", "method": "GET",
                 "path": "/_nest/events", "raw_path": b"/_nest/events", "query_string": f"topic={topic}".encode(), "root_path": "",
                 "scheme": "http", "headers": [(b"host", b"testserver"), *cookie], "client": ("127.0.0.1", 1),
                 "server": ("testserver", 80)}
        self.task = asyncio.ensure_future(app(scope, self._receive, self._send))

    async def _receive(self):
        await asyncio.Event().wait()

    async def _send(self, message):
        if message["type"] == "http.response.start":
            self.status = message["status"]
        else:
            self.got += message.get("body", b"").decode()
            self.ended = self.ended or not message.get("more_body", False)


async def until(true, seconds=5.0):
    for _ in range(int(seconds / 0.02)):
        if true():
            return
        await asyncio.sleep(0.02)
    raise AssertionError("not in time")


def test_a_stream_ends_with_its_sign_in_and_the_others_go_on(club):
    nest = club.state.nest
    db, streams = nest.bindings.get("nest.db"), nest.module_state["auth"]["streams"]
    ion, ana = create_keyless(db, "Ion"), create_keyless(db, "Ana")
    here, there, hers = open_session(db, ion, days=9), open_session(db, ion, days=9), open_session(db, ana, days=9)

    def look():
        streams.close(ended_among(db, list(streams.open)))

    async def play():
        mine, other, another, guest = Page(club, here), Page(club, there), Page(club, hers), Page(club, topic="all")
        pages = [mine, other, another, guest]
        await until(lambda: all("retry" in p.got for p in pages) and nest.broker.subscribers("t") == 3)
        assert set(streams.open) == {token_id(t) for t in (here, there, hers)}  # a visitor's is nobody's
        look()
        nest.broker.publish("t", "word", "first")
        await until(lambda: all("first" in p.got for p in (mine, other, another)))
        close_other_sessions(db, ion.id, here)
        look()
        await until(lambda: other.task.done())
        assert other.ended and other.task.exception() is None  # ended as an answer ends, no fault in the log
        nest.broker.publish("t", "word", "second")
        await until(lambda: "second" in mine.got and "second" in another.got)
        assert "second" not in other.got and nest.broker.subscribers("t") == 2 and token_id(there) not in streams.open
        again = Page(club, there)  # the page asks again, as a browser does
        await until(lambda: again.task.done())
        assert again.status == 403
        with db.session() as s, s.begin():  # an account barred: its pages too
            s.execute(update(User).where(User.id == ana.id).values(active=False))
        look()
        await until(lambda: another.task.done())
        assert not mine.task.done() and not guest.task.done()
        for p in (mine, guest):  # the browser gone: nothing of it is kept
            p.task.cancel()
        await asyncio.gather(mine.task, guest.task, return_exceptions=True)
        await until(lambda: not streams.open and nest.broker.subscribers("t") == 0)

    asyncio.run(play())
