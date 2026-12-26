"""Who may read and write a room, and as whom: the application's, by its keys' prefix.

    nest_chat.register("mygame.", policy)   # policy.access(request, room) -> Access | None
                                            # policy.account(speaker) -> their account, if it has it
                                            # policy.keep_days(request, room) -> days kept, if not the setting's
                                            # policy.judges(request, room) -> whether this moderator sees to its
                                            #   messages (not said: every one who holds chat.moderate)

The site's own rooms (``site.``) are for signed-in members: ``site.room.<name>`` for all of
them, ``site.talk.u<a>.u<b>`` for those two.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Protocol


@dataclass(frozen=True)
class Access:
    speaker: str  # who one is in the room (the app's id: "u7", "voievodate.c412")
    name: str  # the name shown beside what they say
    write: bool = True
    members: tuple[tuple[str, str], ...] = ()  # a talk's two (speaker, name): kept, read marks
    title: str = ""
    user_id: int | None = None  # the account behind them (blocks, moderation; never shown)


class Policy(Protocol):
    def access(self, request: Any, room: str) -> Access | None: ...


_policies: dict[str, Policy] = {}


def register(prefix: str, policy: Policy) -> None:
    """The policy for the rooms whose key begins with ``prefix``."""
    _policies[prefix] = policy


def policy_for(room: str) -> Policy | None:
    best = max((p for p in _policies if room.startswith(p)), key=len, default=None)
    return _policies[best] if best is not None else None


def access(request: Any, room: str) -> Access | None:
    p = policy_for(room)
    return p.access(request, room) if p is not None else None


def judges(request: Any, room: str) -> bool:
    """Whether a moderator of the chat may see a room's reported messages, and judge them."""
    ask = getattr(policy_for(room), "judges", None)
    return ask is None or bool(ask(request, room))


class SitePolicy:
    """The site's rooms: any signed-in member in site.room.<name>; site.talk.u<a>.u<b>, those two."""

    def __init__(self, names: Any):
        self.names = names  # (request, [user ids]) -> {id: name}

    def account(self, speaker: str) -> int | None:
        """The account behind a speaker (``u7``): whose blocks hold back a talk's messages."""
        return int(speaker[1:]) if speaker[:1] == "u" and speaker[1:].isdigit() else None

    def access(self, request: Any, room: str) -> Access | None:
        from nest_auth import current_user  # noqa: PLC0415

        user = current_user(request)
        if user is None:
            return None
        me = f"u{user.id}"
        parts = room.split(".")
        if len(parts) == 3 and parts[1] == "room" and parts[2]:
            return Access(
                me, self.names(request, [user.id]).get(user.id, me), title=parts[2], user_id=user.id
            )
        if len(parts) == 4 and parts[1] == "talk" and me in parts[2:] and parts[2] != parts[3]:
            ids = [int(x[1:]) for x in parts[2:] if x[1:].isdigit()]
            names = self.names(request, ids)
            members = tuple((f"u{i}", names.get(i, f"u{i}")) for i in ids)
            return Access(me, names.get(user.id, me), members=members, user_id=user.id)
        return None
