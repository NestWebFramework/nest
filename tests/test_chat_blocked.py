"""people.blocked, as the chat answers it where the setting ``tell_blocked`` says so: the accounts whose words one hears no more, for the
modules that ask."""

import test_forum_scopes
from nest_chat import service
from test_forum_scopes import app  # noqa: F401 - the fixture

from nest import create_app

__all__ = ["app"]


def test_nobody_is_told_until_the_setting_says_so(app):  # noqa: F811
    assert not app.state.nest.answered("people.blocked"), "the forum of an application that has a chat stays as it was"


def test_whom_one_blocked_in_the_chat_is_told_to_the_other_modules(tmp_path):
    app = create_app(test_forum_scopes.HELLO, environ={"NEST_APP_WORKSPACE": str(tmp_path / "ws"), "NEST_HELLO__CHAT__TELL_BLOCKED": "true"})  # noqa: F811
    nest = app.state.nest
    db = nest.bindings.get("nest.db")
    assert nest.answering("people.blocked") == ["chat"]
    assert nest.gather("people.blocked", 1) == [set()]
    for speaker in ("u7", "u12", "game.w1.c9", "u", "user3", "u3x"):  # (the application's own names are no accounts)
        service.block(db, 1, speaker)
    assert nest.gather("people.blocked", 1) == [{7, 12}]
    assert nest.gather("people.blocked", 7) == [set()], "who was blocked is not told of it"
    service.block(db, 1, "u7", on=False)
    assert nest.gather("people.blocked", 1) == [{12}]
