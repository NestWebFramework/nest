"""What the team does to the proposals, in the audit log."""

from __future__ import annotations

from typing import Any

from nest import translator
from nest.host import module_state
from nest_proposals import service


def _steps(s: Any, before: str, after: str) -> tuple[str, str]:
    """"step" or "step/version", each by its word."""

    def word(text: str) -> str:
        step, _sep, version = text.partition("/")
        said = s._(service.LABELS[step]) if step in service.LABELS else step
        return f"{said}: {version}" if version else said

    return word(before), word(after)


def _numbers(s: Any, before: str, after: str) -> tuple[str, str]:
    return tuple(s._("Proposal {n}", n=x) if x else "" for x in (before, after))


ACTS: dict[str, Any] = {
    "proposals.step": ("Proposal moved to a step", _steps),
    "proposals.document": "Document put in as a draft",
    "proposals.change": "Document changed",
    "proposals.version": "New version of a document",
    "proposals.publish": "Document published",
    "proposals.delete": "Draft deleted",
    "proposals.sort": "Proposal's tags and links changed",
    "proposals.join": ("Proposal joined to another", _numbers),
    "proposals.part": ("Proposal on its own again", _numbers),
    "proposals.poll": "Poll opened under a proposal",
    "proposals.tags": "List of the tags changed",
}


def names(asked: Any) -> dict[tuple[str, str], dict[str, Any]]:
    """audit.names: a proposal by its title, a shelf by its name."""
    request, wanted = asked
    state, _ = module_state(request, "proposals"), translator(request).scoped("proposals")[0]
    numbers = {t.rpartition(":")[2] for t, _scope in wanted if t.startswith("proposals.item:")}
    found = service.many(request.app.state.nest.bindings.get("nest.db"), {int(n) for n in numbers if n.isdecimal() and len(n) < 10})
    out = {}
    for target, scope in wanted:
        kind, _sep, key = target.partition(":")
        if kind == "proposals.item" and key.isdecimal():
            p = found.get(int(key)) if len(key) < 10 else None
            there = p is not None and p.shelf in state["shelves"]
            out[target, scope] = {"name": (p.title if p else "") or _("Proposal {n}", n=key), "href": state["url"](p.shelf, p.id) if there else None}
        elif kind == "proposals.shelf" and key in state["shelves"]:
            out[target, scope] = {"name": service.said(state["shelves"][key].title, translator(request).locale), "href": state["url"](key)}
    return out
