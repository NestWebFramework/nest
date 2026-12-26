"""The subjects a message may be about (the setting ``topics``), and what a site may say of each: where its
messages are mailed, and which of the team read them.

    topics           chess = Chess club; data = My data; other = Something else
    topic_addresses  chess = chess@example.org        (the others: to forward_to)
    topic_scopes     chess = club:chess               (read by who holds contact.manage in club:chess too)
    private_topics   data                             (read only by who holds contact.private)

With none of the last three, all messages are read by who holds contact.manage and mailed to forward_to.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from nest_contact.models import Message
from nest_contact.service import EMAIL, topics

MANAGE, PRIVATE = "contact.manage", "contact.private"


def _pairs(settings: Mapping[str, Any], name: str) -> dict[str, str]:
    return dict(topics(settings.get(name)))


def private(settings: Mapping[str, Any]) -> frozenset[str]:
    return frozenset(str(settings.get("private_topics") or "").replace(",", " ").replace(";", " ").split())


def scope_of(settings: Mapping[str, Any], topic: str) -> str:
    """The part of the site a subject belongs to; "" for none."""
    return _pairs(settings, "topic_scopes").get(topic, "")


def address_of(settings: Mapping[str, Any], topic: str) -> str:
    """Where a subject's messages are mailed: its own address, else the general one."""
    return (_pairs(settings, "topic_addresses").get(topic) or str(settings.get("forward_to") or "")).strip()


@dataclass(frozen=True)
class Reach:
    """The subjects someone reads: ``only`` these (None: all), ``but`` those."""

    only: frozenset[str] | None = None
    but: frozenset[str] = frozenset()

    def __contains__(self, topic: object) -> bool:
        return topic not in self.but and (self.only is None or topic in self.only)

    def __bool__(self) -> bool:
        return self.only is None or bool(self.only - self.but)

    def within(self, query: Any) -> Any:
        """A query of messages, kept to these."""
        if self.only is not None:
            query = query.where(Message.topic.in_(self.only))
        return query.where(Message.topic.not_in(self.but)) if self.but else query


ALL = Reach()


def reach(settings: Mapping[str, Any], user: Any) -> Reach:
    """What of the messages ``user`` reads."""
    apart = private(settings)
    also = apart if user.can(PRIVATE) else frozenset()
    if user.can(MANAGE):
        return Reach(but=apart - also)
    theirs = {topic for topic, scope in _pairs(settings, "topic_scopes").items() if user.can_in(scope, MANAGE)}
    return Reach(only=frozenset(theirs - apart) | also)


def problems(settings: Mapping[str, Any]) -> list[tuple[str, dict[str, Any]]]:
    """What the settings say of subjects that are not there, and what is no address, in English."""
    known, out = _pairs(settings, "topics"), []
    named = {*_pairs(settings, "topic_addresses"), *_pairs(settings, "topic_scopes"), *private(settings)}
    out += [("There is no subject '{key}'.", {"key": key[:40]}) for key in sorted(named - set(known))]
    out += [("The address of '{key}' does not look right.", {"key": key[:40]})
            for key, address in _pairs(settings, "topic_addresses").items() if not EMAIL.fullmatch(address)]  # fmt: skip
    return out
