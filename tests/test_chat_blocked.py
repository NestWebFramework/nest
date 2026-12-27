"""people.blocked, as the chat answers it: the accounts whose words one hears no more, for the modules that ask."""

from nest_chat import service
from test_forum_scopes import app  # noqa: F401 - the fixture

__all__ = ["app"]


def test_whom_one_blocked_in_the_chat_is_told_to_the_other_modules(app):  # noqa: F811
    nest = app.state.nest
    db = nest.bindings.get("nest.db")
    assert "chat" in nest.answering("people.blocked")
    assert nest.gather("people.blocked", 1) == [set()]
    for speaker in ("u7", "u12", "game.w1.c9", "u", "user3", "u3x"):  # (the application's own names are no accounts)
        service.block(db, 1, speaker)
    assert nest.gather("people.blocked", 1) == [{7, 12}]
    assert nest.gather("people.blocked", 7) == [set()], "who was blocked is not told of it"
    service.block(db, 1, "u7", on=False)
    assert nest.gather("people.blocked", 1) == [{12}]
