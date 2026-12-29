"""The forum over HTTP; new replies reach every open copy of the topic over SSE."""

from __future__ import annotations

import math
import zlib
from dataclasses import replace
from functools import partial
from typing import Any
from urllib.parse import quote, urlencode, urlsplit

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import RedirectResponse, Response
from markupsafe import Markup
from nest_auth import (
    JUDGED,
    NAME_MAX,
    NAME_MIN,
    CurrentUser,
    act,
    active_user,
    asks_why,
    current_user,
    find_person,
    find_user,
    icons_of,
    known_as,
    marks_beside,
    name_problem,
    place_memo,
    place_shown,
    place_team,
    place_wider,
    rename_alone,
    require,
    require_user,
    tidy_name,
    to_the_step,
    users_by_ids,
    with_permissions,
)
from nest_db import Database
from sqlalchemy import select
from starlette.concurrency import run_in_threadpool

from nest import admin_url, bound, is_htmx, local_path, render, translator
from nest.host import module_state
from nest.text import smileys
from nest_forum import (
    community,
    finding,
    groups,
    judging,
    moderation,
    naming,
    notify,
    places,
    quoting,
    reading,
    service,
    signs,
)
from nest_forum.acts import Asking, on_writing, opening
from nest_forum.finding import search_index  # noqa: F401 (also asked of here)
from nest_forum.models import Board
from nest_forum.service import ForumError

MOST = 2**31 - 1  # a number of a row, as the databases keep it


def _numbers(request: Request) -> None:
    """An address with a number no row can have is not found (a database would fail on it)."""
    if any(isinstance(v, int) and v > MOST for v in request.path_params.values()):
        raise HTTPException(404)


router = APIRouter(route_class=Asking, dependencies=[Depends(_numbers)])


def _body(request: Request, body: str) -> str:
    """A post as written: cleaned by the editor's allow-list when the application has the editor
    (it sends HTML), else kept as plain text."""
    nest = request.app.state.nest
    if nest.answered("editor.clean") and body.lstrip().startswith("<"):
        return nest.lookup("editor.clean", body) or ""
    return body
moderator = require("forum.moderate")


def _state(request: Request) -> dict[str, Any]:
    return module_state(request, "forum")


def _readable(request: Request) -> None:
    if not _state(request)["public_read"] and current_user(request) is None:
        raise HTTPException(404)


def access(ask: Any, user: CurrentUser | None, b: Any, public_read: bool, place: Any = None) -> tuple[bool, bool]:
    """(may read, may post) on this board. A public board: anyone reads (unless public_read
    is off), members post. A board with a scope: those the application lets in (its answer
    to forum.access, {"read": .., "post": ..}, asked through ``ask``); no one else.
    Moderators: everywhere. ``place``: what the application says of a public board (places.may):
    then that is the rule."""
    if place is not None:
        return place.read, place.write
    if user is not None and user.can("forum.moderate"):
        return True, True
    if b.scope is None:
        return (public_read or user is not None), user is not None
    if user is None:
        return False, False
    said = ask({"user": user.id, "scope": b.scope}) or {}
    return bool(said.get("read")), bool(said.get("read") and said.get("post"))


def _may(request: Request, b: Any) -> tuple[bool, bool]:
    """(may read, may post); a board put away (or in one) is read only, for everyone."""
    nest = request.app.state.nest
    read, write = access(
        lambda key: nest.lookup("forum.access", key),
        current_user(request),
        b,
        _state(request)["public_read"],
        place_of(request, b),
    )
    if write and service.archived_in(nest.bindings.get("nest.db"), b):
        write = False
    if write and b.scope is None and (gone := moved(request)) and gone["all"]:
        write = False
    return read, write


def moved(request: Request) -> dict[str, Any] | None:
    """Where the public boards have moved, asked once a request: ``title``, ``url`` (where a topic is begun now) and
    ``all`` (nobody writes here any more; else only new topics are begun there). None: they are here, as ever, and so
    while nobody says where they went."""
    if not hasattr(request.state, "forum_moved"):
        state, found = _state(request), None
        if (how := state.get("moved")) in ("new", "all"):
            said = request.app.state.nest.lookup("forum.moved_to", request) or {"title": state["moved_title"], "url": state["moved_to"]}
            url = str(said.get("url") or "")
            if url.startswith(("https://", "http://")):
                found = {"title": str(said.get("title") or "") or urlsplit(url).netloc, "url": url, "all": how == "all"}
        request.state.forum_moved = found
    return request.state.forum_moved


def _begins_elsewhere(request: Request, db: Any, b: Any) -> dict[str, Any] | None:
    """Where this member begins a topic for this board now: None here, as ever (a moderator too, unless all of it moved)."""
    gone = moved(request) if b.scope is None and not b.owner else None
    return gone if gone and (gone["all"] or not _moderates(request, db, b)) else None


def place_of(request: Request, b: Any) -> Any:
    """What the application says this visitor may do on a public board (nest_auth.Place), asked once a
    request; None: the forum's own rules hold."""
    nest = request.app.state.nest
    return places.may(nest, nest.bindings.get("nest.db"), b, current_user(request), place_memo(request)) if b is not None else None


def closed(request: Request) -> frozenset[int]:
    """The public boards this visitor may not read: in no list, count or search of theirs."""
    nest = request.app.state.nest
    return places.closed(nest, nest.bindings.get("nest.db"), current_user(request), place_memo(request))


def blocked_by(request: Request) -> frozenset[int]:
    """Whom this visitor blocked (people.blocked), asked once a request."""
    user = current_user(request)
    return places.blocked(request.app.state.nest, user.id if user else None, place_memo(request))


def signs_on(request: Request) -> tuple[str, ...]:
    """The signs members put under a post here; none: the thanks alone."""
    return signs.offered(_state(request).get("signs"))


def names_only(request: Request) -> bool:
    """Whether this visitor sees members' names and nothing else of them (no profile, no picture, no
    mark): one without an account, where the application says who reads each place."""
    return current_user(request) is None and request.app.state.nest.answered("place.access")


def _admin(request: Request) -> str | None:
    """The forum's admin pages, if the application has an admin panel."""
    return admin_url(request, "forum") if request.app.state.nest.admin_root else None


def _board_or_404(request: Request, b: Any, *, post: bool = False) -> Any:
    """The board, if this visitor may read it (and post, if asked): a board one may not
    read is not found, so a private one does not say it is there."""
    if b is None:
        raise HTTPException(404)
    read, write = _may(request, b)
    if not read or (post and not write):
        nest = request.app.state.nest
        if not nest.answered("place.access") and would_moderate(request, b) and not (
                post and service.archived_in(nest.bindings.get("nest.db"), b)):
            raise to_the_step(request)
        raise HTTPException(404)
    return b


def would_moderate(request: Request, b: Any) -> bool:
    """Whether this member moderates the board once the panel's step is taken on this device (auth's ``panel_step``):
    refused, they are led to it."""
    user = current_user(request)
    return user is not None and user.asleep and user.sleeps("forum.moderate", scopes=[_scope(request, b)])


def names_for(request: Request, db: Any, b: Any, ids: list[int]) -> dict[int, Any]:
    """The names posts show: on a public board, when public_names is account, an account's own
    name where it has one (its keepers, its moderators), else as the application knows its
    person (a game: the player's character), else "A player #12"; never an email. Elsewhere,
    as the application knows its people."""
    return named_as(request.app.state.nest, db, ids, account=(b is None or b.scope is None) and _state(request).get("public_names") == "account",
                    nameless=translator(request)("A player"))


def named_as(nest: Any, db: Any, ids: list[int], *, account: bool, nameless: str) -> dict[int, Any]:
    """names_for, where no request is at hand; ``account``: by the accounts' own names (a public board of theirs)."""
    if account:
        found = users_by_ids(db, ids)
        unnamed = [uid for uid, u in found.items() if not (u.name or "").strip()]
        known = known_as(nest, db, unnamed) if unnamed else {}
        return {
            uid: replace(u, name=(u.name or "").strip() or _label(known.get(uid)) or f"{nameless} #{uid}", email="")
            for uid, u in found.items()
        }
    return known_as(nest, db, ids)


def notice_names(nest: Any, db: Any, found: list[Any], *, account: bool, nameless: str) -> dict[int, Any]:
    """Of each notice (notify.notices), who did what it tells, by the notice's number: on a board with a scope as the application knows
    its people, for the account's own name would say whose a character is. One who is gone is not among them."""
    with db.session() as s:
        scoped = set(s.scalars(select(Board.id).where(Board.id.in_({t.board_id for _n, _p, t in found}), Board.scope.is_not(None))))
    out: dict[int, Any] = {}
    for public in (True, False):
        some = {n.id: n.actor_id for n, _p, t in found if n.kind != "step" and n.actor_id and (t.board_id not in scoped) is public}
        named = named_as(nest, db, list(set(some.values())), account=public and account, nameless=nameless) if some else {}
        out |= {i: named[uid] for i, uid in some.items() if uid in named}
    return out


def _label(u: Any) -> str:
    """The application's name for a person, if it has one ("?": none)."""
    name = (getattr(u, "name", "") or "").strip()
    return "" if name == "?" else name


def _person(nest: Any, db: Any, user_id: int) -> str:
    """The name the application knows an account by (a game: its character's), if it names its people."""
    return _label(known_as(nest, db, [user_id]).get(user_id)) if nest.answered("people.label") else ""


def _marked(request: Request, user: Any) -> bool:
    """Whether this account's posts on public boards bear the mark of those who moderate."""
    return bool(_state(request).get("staff_mark")) and (  # (the mark stands also while their role rests on this device)
        user.can_anywhere("forum.moderate") or user.sleeps("forum.moderate"))


def own_name(nest: Any, db: Any, user: Any) -> bool:
    """Whether an account has a name of its own: one, and not what the application knows its
    person by (a game's account is first named as its character)."""
    name = tidy_name(user.name)
    return bool(name) and name.casefold() != tidy_name(_person(nest, db, user.id)).casefold()


def needs_name(request: Request, b: Any, user: Any) -> bool:
    """Whether this member must choose the name they post under first: a public board of the
    accounts' own names, and an account with no name nor one the application knows it by (a
    game's player posts under its character's). One whose posts bear the staff mark: a name of
    the account's own, for the mark beside a character's would tell who plays it."""
    if user is None or (b is not None and b.scope is not None) or _state(request).get("public_names") != "account":
        return False
    nest = request.app.state.nest
    db = nest.bindings.get("nest.db")
    if _marked(request, user):
        return not own_name(nest, db, user)
    if (user.name or "").strip():
        return False
    return not _label(known_as(nest, db, [user.id]).get(user.id))


def take_name(db: Any, user: Any, given: str, *, reserved: str | None = None, nest: Any = None, marked: bool = False) -> str:
    """The name a member chose to post under, kept as their account's (ForumError: not one);
    ``reserved``: the words kept for those with a role (None: the accounts' setting); ``nest``: with
    it, nor a name the application knows another by; ``marked`` (the staff mark stands beside
    it): nor the one it knows this member by."""
    name = tidy_name(given)
    if not name:
        raise ForumError("Choose the name you post under first.")
    if marked and nest is not None and not own_name(nest, db, replace(user, name=name)):
        raise ForumError("Beside your name stands the moderators' mark: choose another name than your character's.")
    why = name_problem(db, name, user=user, reserved=reserved, nest=nest)
    if why == "length":
        raise ForumError("A name has {a} to {b} characters.", a=NAME_MIN, b=NAME_MAX)
    if why == "address":
        raise ForumError("A name is neither an email nor an address.")
    if why == "mixed":
        raise ForumError("A name is written with the letters of one alphabet.")
    if why == "reserved":
        raise ForumError("This name is kept for those who look after the site: choose another.")
    if why or not rename_alone(db, user.id, name, nest=nest):
        raise ForumError("Someone already posts under this name.")
    return name


def bar(request: Request, db: Any) -> dict[str, Any]:
    """What the forum's bar shows on its public pages: how many topics are new to this member,
    and to a moderator how many posts wait for a look."""
    user = current_user(request)
    reports = None
    if user is not None and request.app.state.nest.answered("reports.open"):  # one page for all the site's reports
        reports = (request.app.state.nest.lookup("reports.open", request) or {}).get("count")
    elif user is not None:
        mine = _looked_after(request, db, user)
        if mine is None or mine:
            reports = moderation.count_open(db, mine)
    shut = closed(request)
    return {"bar": True, "new_count": len(reading.new_topics(db, user.id, without=shut)) if user else 0, "reports": reports,
            "notices": _notices_new(request, db, user, shut) if user else 0}


def _notices_new(request: Request, db: Any, user: CurrentUser, closed_to: frozenset[int]) -> int:
    """How many notices are new to this member; with ``answers``, of what they would find on the notices' page, as the bell counts them."""
    if not _state(request).get("answers"):
        return notify.unread_count(db, user.id, without=closed_to, blocked=blocked_by(request))
    return notify.unread_count(db, user.id, without=places.shut(request.app.state.nest, db, user, place_memo(request)), blocked=blocked_by(request), shown=True)


def _looked_after(request: Request, db: Any, user: CurrentUser) -> list[int] | None:
    """The boards whose reports this member sees to; None: all of them."""
    if not request.app.state.nest.answered("place.access"):
        return None if user.can("forum.moderate") else moderation.moderated_boards(db, user.id)
    return [r.board.id for r in service.boards(db, scoped=True) if _moderates(request, db, r.board)]


def _reader(request: Request, db: Any, b: Any) -> Any:
    """Whether another member may read this board, by their number."""
    nest, state = request.app.state.nest, _state(request)

    def reads(uid: int) -> bool:
        u = users_by_ids(db, [uid]).get(uid)
        place = None
        if u is not None and b.scope is None and nest.answered("place.access"):
            u = with_permissions(request.app, u)
            place = places.may(nest, db, b, u)
        return u is not None and access(lambda key: nest.lookup("forum.access", key), u, b, state["public_read"], place)[0]

    return reads


def _named(request: Request, db: Any, b: Any, bodies: list[str], me: int = 0, *, fresh: bool = False) -> naming.Named | None:
    """The names in these posts (the setting ``mentions``; None: they are not marked), of those who may read the board: any other
    name stays as it was typed. ``me``: the reader, whose own name is marked a little more. ``fresh``: for a post just written."""
    state, nest = _state(request), request.app.state.nest
    if not state.get("mentions") or b is None:
        return None
    said = [str(state["shown"](body)) for body in bodies if "@" in (body or "")]
    tries = [t for html in said for t in naming.candidates([text for _raw, text in naming.pieces(html) if text is not None])]
    known = naming.people(nest, db, tries, accounts=b.scope is None and state.get("public_names") == "account", found=state["found"], fresh=fresh) if tries else {}
    if known and not _open_to_all(request, db, b):
        reads = _reader(request, db, b)
        may = {uid: reads(uid) for uid in list(dict.fromkeys(known.values()))[:NAMED_LOOKED_AT]}
        known = {k: uid for k, uid in known.items() if may.get(uid)}
    return naming.Named(known, me)


NAMED_LOOKED_AT = 60  # different members named on a page of a board not everyone reads, of whom it is asked whether they read it


def _open_to_all(request: Request, db: Any, b: Any) -> bool:
    """Whether every member reads the board: it has no scope and, where the application says who reads each, a visitor may."""
    nest = request.app.state.nest
    place = places.may(nest, db, b, None)
    return b.scope is None and (place is None or place.read)


def _telling(request: Request, db: Any, p: Any, t: Any, b: Any) -> dict[str, Any]:
    """How those a post concerns are told of it (notify): who has a name, who may read it, by what words, on their devices."""
    nest = request.app.state.nest
    state = _state(request)
    _ = translator(request)
    public = b.scope is None and state.get("public_names") == "account"
    find = (lambda name: find_user(db, name) or find_person(nest, db, name)) if public else (lambda name: find_person(nest, db, name))
    reads = _reader(request, db, b)
    readers: dict[int, bool] = {}

    def may_read(uid: int) -> bool:
        if uid not in readers:  # (nobody is told of what one they blocked did)
            readers[uid] = reads(uid) and p.author_id not in places.blocked(nest, uid)
        return readers[uid]

    who = names_for(request, db, b, [p.author_id]).get(p.author_id)
    name = who.label if who is not None else "?"
    what = {"reply": _("{name} replied in “{topic}”"), "topic": _("{name} began “{topic}”"),
            "quote": _("{name} quoted you in “{topic}”"), "mention": _("{name} named you in “{topic}”")}

    def said(kind: str, _uid: int) -> dict[str, str]:
        return {"body": what[kind].format(name=name, topic=t.title)}

    push = None
    if nest.answered("push.schedule"):
        from datetime import UTC, datetime  # noqa: PLC0415

        def push(uid: int, data: dict[str, Any]) -> None:
            for ep in notify.endpoints(db, uid):
                nest.lookup("push.schedule", {
                    "endpoint": ep, "ref": f"forum:{p.id}:{uid}", "due": datetime.now(UTC),
                    "message": {"title": _("Forum"), "body": data.get("body", ""), "url": f"{state['base']}/p/{p.id}",
                                "tag": f"forum-{t.id}"}})

    return {"find": find, "may_read": may_read, "push": push, "said": said}


def _said_in(request: Request, body: str) -> str:
    """A post's words, where names are looked for: not in those it quotes."""
    words = finding.plain(body)
    return quoting.own_words(words) if _state(request).get("answers") else words


def tell(request: Request, db: Any, p: Any, t: Any, b: Any, *, new_topic: bool) -> None:
    """Those a new post concerns told (notify.post_written): on the site, and on their devices."""
    named = _named(request, db, b, [p.body], fresh=True)
    notify.post_written(db, p, t, b, new_topic=new_topic, text=_said_in(request, p.body), **_telling(request, db, p, t, b),
                        named=named.who(str(_state(request)["shown"](p.body))) if named is not None else None)


def tell_named(request: Request, db: Any, p: Any, b: Any, before: str, by: int) -> None:
    """Those named by an edit of one's own post, and not before it, told (with ``answers`` or ``mentions``)."""
    state = _state(request)
    if not (state.get("answers") or state.get("mentions")) or by != p.author_id:
        return
    t = service.topic(db, p.topic_id)
    if t is None:
        return
    added, named = None, _named(request, db, b, [p.body, before], fresh=True)
    if named is not None:
        had = named.who(str(state["shown"](before)))
        added = [uid for uid in named.who(str(state["shown"](p.body))) if uid not in had]
    notify.name_added(db, p, t, was=_said_in(request, before), now=_said_in(request, p.body), **_telling(request, db, p, t, b), added=added)


def storage_of(request: Request) -> Any:
    """The application's storage (pictures), if it has one."""
    try:
        return request.app.state.nest.bindings.get("nest.storage")
    except LookupError:
        return None


def limits_of(request: Request) -> community.Limits:
    return community.Limits.of(_state(request))


def pictures_on(request: Request) -> bool:
    """Whether members may put pictures with posts here (the setting, and somewhere to keep them)."""
    return bool(_state(request).get("pictures")) and storage_of(request) is not None


def avatars_on(request: Request) -> bool:
    return bool(_state(request).get("avatars")) and storage_of(request) is not None


async def _pictures(request: Request, form: Any, field: str = "images", *, allowed: bool = True) -> list[bytes]:
    """The pictures sent with a form (empty file inputs left out), checked against the forum's
    limits before anything is kept; none taken where they are not allowed."""
    out = []
    limits = limits_of(request)
    for f in form.getlist(field) if hasattr(form, "getlist") else []:
        if hasattr(f, "read"):
            data = await f.read(limits.most_bytes + 1)
            if data:
                out.append(data)
    if out and not allowed:
        raise ForumError("Pictures are not taken here.")
    if len(out) > limits.per_post:
        raise ForumError("A post has at most {n} pictures.", n=limits.per_post)
    for data in out:
        await run_in_threadpool(lambda d=data: community.encode(d, 16, limits=limits))  # checked first
    return out


def profiles_shown(request: Request, b: Any) -> bool:
    """Whether the board's posts show members' profiles (their pictures, a line, a link): a
    public board of the accounts' own names (never a scoped one: there they are characters)."""
    return (b is None or b.scope is None) and _state(request).get("public_names") == "account" and not names_only(request)


def staff_of(request: Request, b: Any, names: dict[int, Any]) -> set[int]:
    """Those among these authors (as names_for gives them) who may moderate the forum, marked
    beside their posts where the site says so (staff_mark): on public boards only, for a scoped
    one shows characters and never says who plays them; so too only beside the account's own name,
    never a character's. An account no longer active has no mark."""
    if not _state(request).get("staff_mark") or (b is not None and b.scope is not None):
        return set()
    nest = request.app.state.nest
    db = nest.bindings.get("nest.db")
    if b is not None and (told := place_team(nest, places.name_of(db, b))) is not None:  # the application's word
        return {uid for uid in names if uid in told}
    out = set()
    entrusted: Any = ()
    if names and nest.answered("place.access"):  # a part of the site has its own: theirs is a role in it alone
        entrusted = nest.lookup("auth.entrusted", None) or ()
    for uid, shown in names.items():  # (few hold a role: the others are asked nothing more)
        if not (shown.roles or uid in entrusted) or not with_permissions(request.app, shown).can_anywhere("forum.moderate"):
            continue
        its = active_user(db, uid)  # none: no longer active, so it moderates nothing
        if its is not None and shown.name.strip() == its.name.strip() and own_name(nest, db, its):
            out.add(uid)
    return out


def marks_of(request: Request, b: Any, ids: list[int]) -> dict[int, list[dict[str, str]]]:
    """The marks the application puts beside these members' names (people.marks), in the page's
    language; none on a scoped board, which never says whose its characters are."""
    if (b is not None and b.scope is not None) or names_only(request):
        return {}
    found = marks_beside(request.app.state.nest, ids)
    return {uid: [{"text": groups.words(request, m["text"]), "colour": m["colour"]} for m in marks] for uid, marks in found.items()}


def icons_for(request: Request, b: Any, ids: list[int]) -> dict[int, dict[str, str]]:
    """These members' icons (nest_auth.icons_of), beside the accounts' own names alone: never on a scoped board, nor
    where the public ones show other names, for an icon would say whose they are. Whoever reads the board sees them."""
    if (b is not None and b.scope is not None) or _state(request).get("public_names") != "account":
        return {}
    user = current_user(request)
    found = icons_of(request, {*(i for i in ids if i), *([user.id] if user else [])})  # (0: nobody here wrote it)
    return {uid: icon for uid, icon in found.items() if uid in ids}


def _moderates(request: Request, db: Any, b: Any) -> bool:
    """Whether the visitor moderates this board (the forum's moderators, or the board's own; where the
    application says who judges each place: those, and the board's own)."""
    user, place = current_user(request), place_of(request, b)
    if place is not None:
        return user is not None and place.read and (place.judge or moderation.named(db, user.id, b))
    return moderation.moderates(db, user, b)


def _gives_status(request: Request, db: Any, b: Any) -> bool:
    """Whether one of its moderators says how far a topic has come too: a right of its own (forum.status), which who
    moderates by forum.moderate alone may be without; a board's own moderators have it there."""
    user = current_user(request)
    if user is None or not _moderates(request, db, b):
        return False
    scope = _scope(request, b)
    return user.can_in(scope, "forum.status") or not user.can_in(scope, "forum.moderate") or moderation.named(db, user.id, b)


def _judged(request: Request, db: Any, b: Any, *hidden: bool) -> None:
    """For its moderators alone: 403 to who reads the board; to the others it is not there, nor (``hidden``: whether the
    topic or the post is) what a moderator hid there. One whose role rests on this device is led to wake it."""
    if not _moderates(request, db, b):
        if would_moderate(request, b):
            raise to_the_step(request)
        raise HTTPException(403 if _may(request, b)[0] and not any(hidden) else 404)


def _judged_topic(request: Request, db: Any, topic_id: int) -> tuple[Any, Any]:
    """A topic and its board, for its moderators (_judged)."""
    t, b = _topic_and_board(db, topic_id)
    _judged(request, db, b, t.hidden)
    return t, b


def _number(text: Any) -> int:
    """A form's number of a row; 0 when it is none."""
    text = str(text or "")
    return int(text) if text.isascii() and text.isdigit() and len(text) <= 10 and int(text) <= MOST else 0


def _scope(request: Request, b: Any) -> str:
    """The part of the site where a mute given on this board by this visitor holds ("": everywhere)."""
    place = place_of(request, b)
    return place.scope if place is not None else ""


def _local(request: Request, when: Any) -> str:
    """A time kept in UTC, as the site tells it (its zone)."""
    from datetime import UTC  # noqa: PLC0415

    tz = getattr(request.app.state.nest, "timezone", None)
    at = when.replace(tzinfo=UTC)
    return (at.astimezone(tz) if tz is not None else at).strftime("%d.%m.%Y %H:%M")


def _held(request: Request, db: Any, user: Any, b: Any = None) -> Any:
    """Until when a moderator keeps this member from writing (everywhere, or in the board's part of the site); None: nobody does."""
    place, scope = place_of(request, b), _scope(request, b)
    ends = [moderation.muted_until(db, user.id), moderation.muted_until(db, user.id, scope) if scope else None,
            place.held if place is not None else None]
    return max((x for x in ends if x is not None), default=None)


def _not_muted(request: Request, db: Any, user: Any, b: Any = None) -> None:
    """A member a moderator kept from writing: told until when (ForumError)."""
    until = _held(request, db, user, b)
    if until is not None:
        raise ForumError("A moderator has kept you from writing in the forum until {until}.", until=_local(request, until))


def _topic_and_board(db: Any, topic_id: int) -> tuple[Any, Any]:
    t = service.topic(db, topic_id)
    b = service.board_by_id(db, t.board_id) if t is not None else None
    if t is None or b is None:
        raise HTTPException(404)
    return t, b


def _sibling_boards(request: Request, db: Any, b: Any) -> list[Any]:
    """The boards a topic of this one may be moved to: those of the same scope, not archived, that this
    moderator moderates and nobody reads who may not read this one."""
    return [] if b.owner else [r.board for r in service.boards(db, scoped=True)
            if r.board.scope == b.scope and not r.board.owner and not r.board.archived and r.board.id != b.id
            and (not request.app.state.nest.answered("place.access") or _moderates(request, db, r.board))
            and not _wider(request, db, b, r.board)]


def _wider(request: Request, db: Any, b: Any, to: Any) -> bool:
    """Whether what was written on ``b`` would be read by more people on ``to``."""
    if b.scope is not None or to.scope is not None:
        return False  # (their members: the application's word, the same for one scope)
    return place_wider(request.app.state.nest, places.name_of(db, b), places.name_of(db, to))


def _not_wider(request: Request, db: Any, b: Any, to: Any) -> None:
    if _wider(request, db, b, to):
        raise HTTPException(400, translator(request)("More people read that board: what was written here is not moved there."))


def home_of(request: Request, b: Any, t: Any = None) -> str:
    """The page another module shows this board (or this topic of it) on: its answer to forum.home; "": the forum's own."""
    if b is None or not b.owner:
        return ""
    said = request.app.state.nest.lookup("forum.home", {"owner": b.owner, "board": b.slug, "topic": t.id if t is not None else None})
    return local_path(str(said or ""), "")


def _not_owned(*boards: Any) -> None:
    """Its topics are begun, moved and joined on the pages of the module that owns it."""
    if any(b is not None and b.owner for b in boards):
        raise HTTPException(404)


def topic_url(base: str, t: Any) -> str:
    return f"{base}/t/{t.id}/{quote(t.slug)}"


def _page(request: Request) -> int:
    try:
        return max(1, min(int(request.query_params.get("page", "1")), 100_000))
    except ValueError:
        return 1


@router.get("/recent")
def recent(request: Request, db: Database = bound(Database)):
    """The latest activity on the public boards: every topic, those new to this member, those
    nobody has answered, those they wrote in."""
    _readable(request)
    user = current_user(request)
    show = request.query_params.get("show", "latest")
    if show not in finding.SHOWS or (show in ("new", "mine") and user is None):
        show = "latest"
    page, per_page = _page(request), _state(request)["topics_per_page"]
    new_ids = reading.new_topics(db, user.id, without=closed(request)) if user else []
    rows, total = finding.activity(
        db, show, user_id=user.id if user else None, page=page, per_page=per_page, new_ids=new_ids, without=closed(request)
    )
    topics = [t for t, _b in rows]
    names = names_for(
        request, db, None, [t.author_id for t in topics] + [t.last_author_id for t in topics if t.last_author_id]
    )
    return render(
        request,
        "forum/recent.html",
        fragment="topics",
        rows=rows,
        colours=groups.colours(request, db, [b for _t, b in rows]),
        names=names,
        show=show,
        shows=finding.SHOWS,
        unread=set(new_ids) & {t.id for t in topics},
        polls=community.polls_of(db, [t.id for t in topics]),
        page=page,
        pages=max(1, math.ceil(total / per_page)),
        base=_state(request)["base"],
        **bar(request, db),
    )


@router.get("/search")
def search(request: Request, db: Database = bound(Database)):
    """The posts of the public boards these words are in."""
    _readable(request)
    q = request.query_params.get("q", "").strip()[:200]
    page, per_page = _page(request), 20
    found, total = finding.search(
        search_index(request), db, _state(request)["base"], q, page=page, per_page=per_page, without=closed(request),
        faces=bool(_state(request).get("smileys")),
    )
    names = names_for(request, db, None, [f.author_id for f in found])
    return render(
        request,
        "forum/search.html",
        q=q,
        found=found,
        colours=groups.colours(request, db, [f.board for f in found]),
        total=total,
        names=names,
        page=page,
        pages=max(1, math.ceil(total / per_page)),
        base=_state(request)["base"],
        **bar(request, db),
    )


@router.get("/p/{post_id:int}")
def permalink(request: Request, post_id: int, db: Database = bound(Database)):
    """A post's own address: its topic, at the page it is on."""
    state = _state(request)
    p = service.post(db, post_id)
    t = service.topic(db, p.topic_id) if p is not None else None
    moderating = t is not None and _moderates(request, db, service.board_by_id(db, t.board_id))
    if t is None or ((t.hidden or p.hidden) and not moderating):
        raise HTTPException(404)
    _board_or_404(request, service.board_by_id(db, t.board_id))
    b = service.board_by_id(db, t.board_id)
    home = home_of(request, b, t)
    page = finding.page_of(db, p, state["posts_per_page"], own_part=bool(home)) if not (home and p.part) else 1
    at = f"?page={page}" if page > 1 else ""
    return RedirectResponse(f"{home or topic_url(state['base'], t)}{at}#post-{p.id}", status_code=303)


@router.post("/read")
async def read_all(request: Request, user: CurrentUser = Depends(require_user), db: Database = bound(Database)):
    """Everything in the forum read."""
    await run_in_threadpool(reading.mark_read, db, user.id)
    back = request.headers.get("referer") or ""
    base = _state(request)["base"]
    return RedirectResponse(back if _ours(request, back) else f"{base}/", status_code=303)


@router.post("/{slug}/read")
async def read_board(
    request: Request, slug: str, user: CurrentUser = Depends(require_user), db: Database = bound(Database)
):
    """Everything in a board (and the boards in it) read."""
    b = await run_in_threadpool(service.board, db, slug)
    b = await run_in_threadpool(lambda: _board_or_404(request, b))
    await run_in_threadpool(reading.mark_read, db, user.id, service.subtree(db, b.id))
    return RedirectResponse(f"{_state(request)['base']}/{b.slug}/", status_code=303)


def _ours(request: Request, url: str) -> bool:
    """A page of this site (where to go back to after a form)."""
    u = urlsplit(url)
    return bool(url) and u.netloc in ("", request.url.netloc) and u.path.startswith(_state(request)["base"] + "/")


@router.get("/")
def index(request: Request, db: Database = bound(Database)):
    _readable(request)
    rows = [r for r in service.boards(db) if r.board.id not in closed(request)]
    names = names_for(
        request, db, None, [r.last.last_author_id for r in rows if r.last and r.last.last_author_id]
    )
    user = current_user(request)
    fresh = reading.boards_with_new(db, user.id) if user else set()
    new_boards = {r.board.id for r in rows if fresh & set(r.ids or [r.board.id])}
    loose, in_groups = groups.grouped(request, rows)
    return render(
        request,
        "forum/index.html",
        rows=rows,
        loose=loose,
        groups=in_groups,
        places={r.board.id: place_shown(request, place_of(request, r.board)) for r in rows},
        names=names,
        new_boards=new_boards,
        base=_state(request)["base"],
        **bar(request, db),
    )


@router.get("/{slug}/")
def board_page(request: Request, slug: str, db: Database = bound(Database)):
    b = _board_or_404(request, service.board(db, slug))
    if home := home_of(request, b):
        return RedirectResponse(home, status_code=303)
    page, per_page = _page(request), _state(request)["topics_per_page"]
    user = current_user(request)
    moderating = _moderates(request, db, b)
    put_away = request.query_params.get("archived") == "1"
    statuses = moderation.statuses_of(b)
    status = request.query_params.get("status") or None
    status = status if status in statuses else None
    by_support = b.support and request.query_params.get("sort") == "support"
    rows, total = service.topics(
        db, b.id, page=page, per_page=per_page, include_hidden=moderating, archived=put_away, status=status,
        by_support=by_support,
    )  # fmt: skip
    here = {"archived": "1" if put_away else "", "status": status or "", "sort": "support" if by_support else ""}
    trail = service.trail(db, b)
    _rows, archived_topics = service.topics(
        db, b.id, page=1, per_page=1, include_hidden=moderating, archived=True
    )
    names = names_for(
        request,
        db,
        b,
        [t.author_id for t in rows] + [t.last_author_id for t in rows if t.last_author_id],
    )
    children = service.boards(db, parent_id=b.id)
    names |= names_for(
        request,
        db,
        b,
        [r.last.last_author_id for r in children if r.last and r.last.last_author_id],
    )
    fresh = reading.boards_with_new(db, user.id) if user and children else set()
    elsewhere = _begins_elsewhere(request, db, b)
    return render(
        request,
        "forum/board.html",
        **(bar(request, db) if b.scope is None else {}),
        unread=reading.unread(db, user.id, rows) if user else set(),
        moderating=moderating,
        may_start=_may(request, b)[1] and (not b.staff_topics or moderating) and not elsewhere,
        elsewhere=elsewhere if user and not b.staff_topics else None,
        place=place_shown(request, place_of(request, b)),
        polls=community.polls_of(db, [t.id for t in rows]),
        statuses=statuses,
        status=status,
        following=notify.follows_board(db, user.id, b.id) if user else False,
        by_support=by_support,
        supporters=community.supporters(db, [t.id for t in rows])[0] if b.support else {},
        at=lambda **to: "?" + urlencode({k: v for k, v in {**here, **to}.items() if v}),
        new_boards={r.board.id for r in children if fresh & set(r.ids or [r.board.id])},
        boards=children,
        trail=trail,
        group=groups.of(request, b, trail),
        fragment="topics",
        board=b,
        topics=rows,
        names=names,
        may_post=_may(request, b)[1],
        archived=service.archived_in(db, b),
        put_away=put_away,
        archived_topics=archived_topics,
        admin=_admin(request),
        page=page,
        pages=max(1, math.ceil(total / per_page)),
        base=_state(request)["base"],
    )


@router.post("/{slug}/boards")
async def add_board(
    request: Request,
    slug: str,
    user: CurrentUser = Depends(require("forum.boards")),
    db: Database = bound(Database),
):
    """A board in this board (moderators): its scope, so its members, are this one's."""
    parent = await run_in_threadpool(service.board, db, slug)
    if parent is None:
        raise HTTPException(404)
    _not_owned(parent)
    if await run_in_threadpool(service.archived_in, db, parent):
        raise HTTPException(400, translator(request)("This board is closed."))
    form = await request.form()
    title = str(form.get("title", "")).strip()[:200]
    if not title:
        raise HTTPException(400, translator(request)("A board needs a title."))
    async with act(request, user, "forum.board_add", ask_why=False, after=title) as a:
        b = await run_in_threadpool(
            lambda: service.ensure_board(
                db,
                title,
                slug=f"{parent.slug}-{title}",
                description=str(form.get("description", "")).strip()[:2000],
                parent=parent,
            )
        )
        a.done(title, target=f"forum.board:{b.id}")
    return RedirectResponse(f"{_state(request)['base']}/{parent.slug}/", status_code=303)


@router.get("/{slug}/new")
def new_topic(
    request: Request,
    slug: str,
    user: CurrentUser = Depends(require_user),
    db: Database = bound(Database),
):
    b = _board_or_404(request, service.board(db, slug))
    if gone := _begins_elsewhere(request, db, b):
        return RedirectResponse(gone["url"], status_code=303)
    b = _board_or_404(request, b, post=True)
    _not_owned(b)
    if b.staff_topics and not _moderates(request, db, b):
        if would_moderate(request, b):
            raise to_the_step(request)
        raise HTTPException(403, translator(request)("Only its moderators start topics here."))
    trail = service.trail(db, b)
    return render(
        request,
        "forum/new.html",
        board=b,
        values={},
        asks=request.query_params.get("poll") == "1",
        place=place_shown(request, place_of(request, b)),
        today=_today(request),
        error=None,
        need_name=needs_name(request, b, user),
        trail=trail,
        group=groups.of(request, b, trail),
        pictures=pictures_on(request), limits=limits_of(request),
        base=_state(request)["base"],
    )


@router.post("/{slug}/new")
async def create_topic(
    request: Request,
    slug: str,
    user: CurrentUser = Depends(require_user),
    db: Database = bound(Database),
):
    b = await run_in_threadpool(service.board, db, slug)
    b = await run_in_threadpool(lambda: _board_or_404(request, b, post=True))
    _not_owned(b)
    if b.staff_topics and not await run_in_threadpool(_moderates, request, db, b):
        if await run_in_threadpool(would_moderate, request, b):
            raise to_the_step(request)
        raise HTTPException(403, translator(request)("Only its moderators start topics here."))
    form = await request.form()
    values = {
        "title": str(form.get("title", "")),
        "body": _body(request, str(form.get("body", ""))),
        "forum_name": str(form.get("forum_name", "")),
        **{k: str(form.get(k, "")) for k in ("poll_question", "poll_options", "poll_ends")},
    }
    asks = form.get("poll") == "1"  # a poll and nothing else: its question is the topic's title too
    if asks:
        values["title"] = values["title"].strip() or " ".join(values["poll_question"].split())[:200]
        values["body"] = values["body"] if values["body"].strip() else values["poll_question"]
    state = _state(request)
    need_name = needs_name(request, b, user)
    try:
        if gone := await run_in_threadpool(_begins_elsewhere, request, db, b):  # (a page opened before: what was typed is kept on it)
            raise ForumError("New topics are begun on {site} now. Copy what you wrote and take it there.", site=gone["title"])
        await run_in_threadpool(service.not_too_many, db, user.id, state["posts_per_minute"])
        await run_in_threadpool(_not_muted, request, db, user, b)
        pictures = await _pictures(request, form, allowed=pictures_on(request))
        question = str(form.get("poll_question", "")).strip()
        options = [o for o in str(form.get("poll_options", "")).splitlines() if o.strip()]
        if asks and not question:
            raise ForumError("A poll needs its question.")
        if question and not 2 <= len(options) <= community.OPTIONS_MOST:
            raise ForumError("A poll has from 2 to {n} choices.", n=community.OPTIONS_MOST)
        ends_at = _ends(request, values["poll_ends"]) if question else None
        if need_name:
            await run_in_threadpool(lambda: take_name(db, user, values["forum_name"],
                                                      nest=request.app.state.nest, marked=_marked(request, user)))
            need_name = False
        t, p = await run_in_threadpool(
            service.start_topic, db, b, user.id, values["title"], values["body"], per_minute=state["posts_per_minute"]
        )
        if pictures:
            await run_in_threadpool(community.add_images, db, storage_of(request), p.id, pictures, limits_of(request))
        if question:
            await run_in_threadpool(community.open_poll, db, t.id, question, options, ends_at)
    except ForumError as e:
        trail = await run_in_threadpool(service.trail, db, b)
        return render(
            request,
            "forum/new.html",
            board=b,
            values=values,
            asks=asks,
            place=place_shown(request, place_of(request, b)),
            today=_today(request),
            need_name=need_name,
            pictures=pictures_on(request), limits=limits_of(request),
            trail=trail,
            group=groups.of(request, b, trail),
            base=state["base"],
            error=translator(request)(e.message, **e.params),
            status_code=400,
        )
    await run_in_threadpool(finding.index_posts, search_index(request), db, state["base"], [p.id])
    await run_in_threadpool(lambda: tell(request, db, p, t, b, new_topic=True))
    return RedirectResponse(topic_url(state["base"], t), status_code=303)


def _today(request: Request) -> str:
    """The site's day (the first a poll may end on)."""
    from datetime import UTC, datetime  # noqa: PLC0415

    return datetime.now(getattr(request.app.state.nest, "timezone", None) or UTC).date().isoformat()


def _ends(request: Request, text: str) -> Any:
    """A poll's last day (2026-12-31) as the moment it ends, in UTC: that day's end by the site's clock;
    None: no day given."""
    from datetime import UTC, date, datetime, time, timedelta  # noqa: PLC0415

    text = (text or "").strip()
    if not text:
        return None
    try:
        day = date.fromisoformat(text)
    except ValueError:
        raise ForumError("Give the poll's last day as a date.") from None
    if not _today(request) <= day.isoformat() <= (date.fromisoformat(_today(request)) + timedelta(days=366)).isoformat():
        raise ForumError("A poll's last day is from today to a year from now.")
    zone = getattr(request.app.state.nest, "timezone", None) or UTC
    return datetime.combine(day + timedelta(days=1), time(), zone).astimezone(UTC).replace(tzinfo=None)


@router.get("/t/{topic_id:int}")
@router.get("/t/{topic_id:int}/{slug}")
def topic_page(request: Request, topic_id: int, slug: str = "", db: Database = bound(Database)):
    state = _state(request)
    user = current_user(request)
    t = service.topic(db, topic_id)
    b0 = service.board_by_id(db, t.board_id) if t is not None else None
    moderating = b0 is not None and _moderates(request, db, b0)
    if t is None or (t.hidden and not moderating):
        if t is not None and would_moderate(request, b0):
            raise to_the_step(request)
        raise HTTPException(404)
    b = _board_or_404(request, b0)
    home = home_of(request, b, t)
    if slug != t.slug and not home:
        return RedirectResponse(topic_url(state["base"], t), status_code=301)
    if request.query_params.get("unread") and user is not None:  # to the first post not yet read
        first = reading.first_unread(db, user.id, t)
        if first is not None:
            return RedirectResponse(f"{state['base']}/p/{first}", status_code=303)
        return RedirectResponse(f"{home or topic_url(state['base'], t)}?last=1", status_code=303)
    if request.query_params.get("last") and "page" not in request.query_params:
        newest = service.newest_post(db, t.id)  # an older post edited since the last reply: to it
        if newest is not None and newest.edited_at is not None:
            return RedirectResponse(f"{state['base']}/p/{newest.id}", status_code=303)
    if home:
        asked = {k: request.query_params[k] for k in ("page", "last", "answer") if k in request.query_params}
        return RedirectResponse(home + (f"?{urlencode(asked)}" if asked else ""), status_code=303)
    return render(request, "forum/topic.html", **shown_topic(request, db, t, b))


def shown_topic(request: Request, db: Any, t: Any, b: Any, part: str | None = None, also: Any = ()) -> dict[str, Any]:
    """What a page of a topic shows, for who asks for it (they may read it: asked before). ``part``: its posts of one part;
    ``also``: others whose icons the page shows, asked for with the authors'."""
    state, user, moderating = _state(request), current_user(request), _moderates(request, db, b)
    per_page = state["posts_per_page"]
    rows, total = service.posts(db, t.id, page=1, per_page=1, include_hidden=moderating, part=part)
    pages = max(1, math.ceil(total / per_page))
    page = (
        min(_page(request), pages)
        if "page" in request.query_params
        else pages
        if request.query_params.get("last")
        else _page(request)
    )
    answered = _answered(request, db, t, user)  # (without a script: the page of the post one answers, the form filled)
    if answered is not None and "page" not in request.query_params and (part is None or part == answered.part):
        page = min(finding.page_of(db, answered, per_page, own_part=part is not None), pages)
    rows, _ = service.posts(db, t.id, page=page, per_page=per_page, include_hidden=moderating, part=part)
    service.count_view(db, t.id)
    if user is not None and rows:
        reading.see(db, user.id, t.id, max(p.edited_at or p.created_at for p in rows))
        notify.read_post(db, user.id, [p.id for p in rows])
    names = names_for(request, db, b, [p.author_id for p in rows])
    trail, may_post = service.trail(db, b), _may(request, b)[1] and not t.archived
    support = None
    if b.support:  # its supporters stand by its title, on every page of it
        counts, mine = community.supporters(db, [t.id], user.id if user else None)
        support = {"n": counts.get(t.id, 0), "mine": t.id in mine,
                   "may": bool(user and may_post and not t.locked and t.author_id not in (0, user.id))}
    return dict(
        **(bar(request, db) if b.scope is None and not b.owner else {}),
        total=total,
        first_n=(page - 1) * per_page,
        need_name=needs_name(request, b, user),
        statuses=moderation.statuses_of(b) if _gives_status(request, db, b) else [],
        move_to=_sibling_boards(request, db, b) if moderating else [],
        place=place_shown(request, place_of(request, b)),
        mute_hours=judging.choices(request, user, _scope(request, b)) if user else [],
        may_report=user is not None,
        following=notify.follows_topic(db, user.id, t.id) if user else False,
        **_post_extras(request, db, b, rows, user, also=also),
        poll=community.poll(db, t.id, user.id if user else None),
        pictures=pictures_on(request), limits=limits_of(request),
        may_close_poll=bool(user and ((user.id == t.author_id and not b.owner) or moderating)),  # (there the module opens it)
        topic=t,
        board=b,
        posts=rows,
        names=names,
        staff=staff_of(request, b, names),
        page=page,
        pages=pages,
        base=state["base"],
        live=page == pages,
        **_answers(request, db, t, b, rows, may_post and not t.locked, answered, names=names),
        named=_named(request, db, b, [p.body for p in rows], user.id if user else 0),
        edit_minutes=state["edit_minutes"],
        may_edit=lambda p: service.may_edit(p, user, state["edit_minutes"], moderating),
        moderating=moderating,
        may_post=may_post,
        support=support,
        admin=_admin(request),
        trail=trail,
        group=groups.of(request, b, trail),
        asks_why=moderating and asks_why(request.app.state.nest),
        error=None,
        body="",
    )


def _post_extras(request: Request, db: Any, b: Any, rows: list[Any], user: Any, *, plain: bool = False, also: Any = ()) -> dict[str, Any]:
    """What a page of posts shows beside them: their pictures, their thanks (those
    of an opening that gathers supporters stand by the topic's title), their authors' profiles and marks (``plain``: not these two)."""
    ids = [p.id for p in rows]
    counts, mine = community.thanks_of(db, ids, user.id if user else None)
    known, under = signs_on(request), {}
    if known:
        under = signs.of(db, rows, known, user.id if user else None, blocked=blocked_by(request) if user else (),
                         may=user is not None and _held(request, db, user, b) is None)
    shown = profiles_shown(request, b) and not plain
    opening = community.opening_of(db, rows[0].topic_id) if rows and b is not None and b.support else 0
    return {"opening": opening, "icons": icons_for(request, b, [*(p.author_id for p in rows), *also]), "marks": {} if plain else marks_of(request, b, [p.author_id for p in rows]), "images": community.images_of(db, ids), "thanks": counts, "thanked": mine, "signs": under, "sign_names": signs.NAMES, "profiles_shown": shown,
            "profiles": community.profiles(db, [p.author_id for p in rows]) if shown else {}}


# --- answers beside the posts (the setting ``answers``) -------------------------------------------


def _answered(request: Request, db: Any, t: Any, user: Any) -> Any:
    """The post an address asks to answer (?answer=<its number>), when it may be answered; None else."""
    asked = _number(request.query_params.get("answer"))
    if not asked or user is None or not _state(request).get("answers"):
        return None
    try:
        return _to_quote(request, db, t, asked)
    except ForumError:
        return None


def _to_quote(request: Request, db: Any, t: Any, post_id: int) -> Any:
    """A post one answers with its words: in this topic, seen by all, its writer not blocked by who answers (ForumError)."""
    p = service.post(db, post_id)
    if p is None or p.topic_id != t.id or p.hidden:
        raise ForumError("This post no longer exists.")
    if p.author_id in blocked_by(request):
        raise ForumError("You blocked who wrote this post.")
    return p


def _name_on(request: Request, db: Any, b: Any, user_id: int) -> str:
    who = names_for(request, db, b, [user_id]).get(user_id)
    return who.label if who is not None else "?"


def _strip(request: Request, db: Any, b: Any, p: Any, chosen: str = "") -> dict[str, Any]:
    """What stands over the box while one answers a post: its number, its writer and their colour, its first words."""
    who, faces = _name_on(request, db, b, p.author_id), bool(_state(request).get("smileys"))
    return {"id": p.id, "who": who, "words": quoting.first_words(p, faces=faces, marks=bool(_state(request).get("marks"))), "chosen": smileys(chosen) if faces else chosen,
            "look": _looks(request, b, {p.author_id: who})[p.author_id]}


def _looks(request: Request, b: Any, names: dict[int, str]) -> dict[int, quoting.Look]:
    """Whose colour these members' posts have ({an account: the name shown}): by the account where the accounts are shown, the same as
    in the hub's rooms; elsewhere by the name, for a colour would tell whose it is. With it the colour of their icon, if they have one."""
    account = (b is None or b.scope is None) and _state(request).get("public_names") == "account"
    icons = icons_for(request, b, list(names))
    return {uid: quoting.Look(zlib.crc32((f"u{uid}" if account else name).encode()) % 8, icons[uid]["colour"] if uid in icons else "") for uid, name in names.items()}


def _answers(request: Request, db: Any, t: Any, b: Any, rows: list[Any], may: bool, answered: Any = None, names: dict[int, Any] | None = None) -> dict[str, Any]:
    """What a page with ``answers`` shows besides: whether one may answer, whom one blocked, the quotes in these posts as this
    reader sees them, whose colour each has, the post being answered. ``names``: the posts' authors, as names_for gives them."""
    state = _state(request)
    if not state.get("answers"):
        return {}
    _, blocked = translator(request).scoped("forum")[0], blocked_by(request)
    quoted, authors = quoting.seen(db, state["base"], t.id, rows, blocked,
                                   gone_says=_("This post is no longer here"), blocked_says=_("A post from someone you blocked"))
    wrote = {p.author_id for p in rows}
    known = dict(names or {})
    if others := {*authors.values(), *wrote} - set(known) - {0}:
        known |= names_for(request, db, b, list(others))
    looks = _looks(request, b, {uid: known[uid].label if uid in known else "?" for uid in {*authors.values(), *wrote}})
    quoted.names.update({i: known[a].label if a in known else "?" for i, a in authors.items()})
    quoted.looks.update({i: looks[a] for i, a in authors.items()})
    return {"answers": True, "looks": looks, "first_id": community.opening_of(db, t.id) if rows else 0, "may_answer": bool(may and current_user(request)), "blocked": blocked, "quoted": quoted,
            "answer_at": topic_url(state["base"], t), "quote": _strip(request, db, b, answered) if answered is not None and may else None}


def posts_html(request: Request, db: Any, t: Any, b: Any, rows: list[Any], *, n: int = 0) -> dict[int, Markup]:
    """Posts of one topic as this reader sees them, with what they may do about each; without those hidden from them (whether they
    may read the board is asked before). ``n``: the number of the one asked for in its topic."""
    user, state, nest = current_user(request), _state(request), request.app.state.nest
    write, judge = _may(request, b)[1], _moderates(request, db, b)
    rows = [p for p in rows if p.topic_id == t.id and (judge or not (p.hidden or t.hidden))]
    names = names_for(request, db, b, [p.author_id for p in rows])
    _, ngettext = translator(request).scoped("forum")
    ctx = {
        **nest.template_context(request), "names": names, "staff": staff_of(request, b, names), "base": state["base"], "moderating": judge, "topic": t, "n": n,
        "mute_hours": judging.choices(request, user, _scope(request, b)) if judge else [], "asks_why": judge and asks_why(nest),
        "may_edit": lambda x: bool(x.author_id) and write and not t.archived and service.may_edit(x, user, state["edit_minutes"], judge),
        **_post_extras(request, db, b, rows, user), **_answers(request, db, t, b, rows, write and not t.archived and not t.locked, names=names),
        "named": _named(request, db, b, [p.body for p in rows], user.id if user else 0),
        "_": _, "ngettext": ngettext,
    }  # fmt: skip
    return {
        p.id: Markup(nest.render_block("forum/topic.html", "post", **{**ctx, "p": p, "may_report": user is not None and bool(p.author_id), "opening": p.id if p.part else ctx["opening"]}))
        for p in rows
    }


def _numbered(request: Request, db: Any, b: Any, p: Any) -> int:
    """The number a post has in its topic, for this reader."""
    return finding.before(db, p, own_part=bool(b.owner), hidden=_moderates(request, db, b)) + 1


def _told_live(request: Request, db: Any, p: Any, t: Any, b: Any, *, n: int) -> str:
    """A new post for the open pages of its topic. With ``answers``, each asks for it as its own reader sees it (what they may do
    with it, whom they blocked); the event, one for all, says only that it is there."""
    if not _state(request).get("answers"):
        return post_html(request, p, controls=False, board=b, n=n)
    at, said = f"{_state(request)['base']}/p/{p.id}", translator(request).scoped("forum")[0]("A new post")
    return str(Markup('<li id="post-{}" class="post forum-coming" hx-get="{}/shown" hx-trigger="load" hx-swap="outerHTML"><a href="{}">{}</a></li>').format(p.id, at, at, said))


@router.get("/p/{post_id:int}/shown")
def post_shown(request: Request, post_id: int, db: Database = bound(Database)):
    """One post, as its topic's page shows it to who asks: for one that came while the page was open."""
    p = service.post(db, post_id)
    if p is None or not _state(request).get("answers"):
        raise HTTPException(404)
    t, b = _topic_and_board(db, p.topic_id)
    _board_or_404(request, b)
    html = posts_html(request, db, t, b, [p], n=_numbered(request, db, b, p)).get(p.id)
    if html is None:
        raise HTTPException(404)
    return Response(html, media_type="text/html", headers={"cache-control": "no-store"})


def post_html(request: Request, p: Any, *, controls: bool, board: Any = None, n: int = 0) -> str:
    nest = request.app.state.nest
    names = names_for(request, nest.bindings.get("nest.db"), board, [p.author_id])
    user = current_user(request) if controls else None
    state, place = _state(request), place_of(request, board)
    return nest.render_block(
        "forum/topic.html",
        "post",
        p=p,
        names=names,
        staff=staff_of(request, board, names),
        base=state["base"],
        csrf_field="",
        may_edit=lambda x: controls and service.may_edit(x, user, state["edit_minutes"], _moderates(request, nest.bindings.get("nest.db"), board)),
        moderating=False,
        n=n,
        named=_named(request, nest.bindings.get("nest.db"), board, [p.body], user.id if user else 0),
        **_post_extras(request, nest.bindings.get("nest.db"), board, [p], None,
                       plain=not controls and place is not None and place.open),  # (visitors follow it live too)
    )


@router.post("/t/{topic_id:int}/reply")
async def reply(
    request: Request,
    topic_id: int,
    user: CurrentUser = Depends(require_user),
    db: Database = bound(Database),
):
    state = _state(request)
    form = await request.form()
    body = _body(request, str(form.get("body", "")))
    t = await run_in_threadpool(service.topic, db, topic_id)
    if t is None:
        raise HTTPException(404)
    b = await run_in_threadpool(service.board_by_id, db, t.board_id)
    b = await run_in_threadpool(lambda: _board_or_404(request, b, post=True))
    need_name = needs_name(request, b, user)
    answered, chosen, more = None, str(form.get("quoted", "")), {}
    if state.get("answers"):  # (the box comes back as it was)
        more = {"answers": True, "answer_at": topic_url(state["base"], t), "live": form.get("here") == "1", "place": place_shown(request, place_of(request, b)),
                "pictures": pictures_on(request), "limits": limits_of(request)}
    try:
        await run_in_threadpool(service.not_too_many, db, user.id, state["posts_per_minute"])
        await run_in_threadpool(_not_muted, request, db, user, b)
        full = body
        if state.get("answers") and _number(form.get("quote")):
            answered = await run_in_threadpool(_to_quote, request, db, t, _number(form.get("quote")))
            full = await run_in_threadpool(_with_quote, request, db, b, answered, chosen, body)
        pictures = await _pictures(request, form, allowed=pictures_on(request))
        if need_name:
            await run_in_threadpool(lambda: take_name(db, user, str(form.get("forum_name", "")),
                                                      nest=request.app.state.nest, marked=_marked(request, user)))
            need_name = False
        p = await run_in_threadpool(service.reply, db, topic_id, user.id, full, per_minute=state["posts_per_minute"])
        if pictures:
            await run_in_threadpool(community.add_images, db, storage_of(request), p.id, pictures, limits_of(request))
    except ForumError as e:
        message = translator(request)(e.message, **e.params)
        if is_htmx(request):
            if answered is not None:
                more["quote"] = await run_in_threadpool(_strip, request, db, b, answered, chosen)
            return render(
                request,
                "forum/topic.html",
                fragment="reply",
                topic=t,
                error=message,
                body=body,
                need_name=need_name,
                forum_name=str(form.get("forum_name", "")),
                base=state["base"],
                **more,
            )
        raise HTTPException(400, message) from None
    await run_in_threadpool(finding.index_posts, search_index(request), db, state["base"], [p.id])
    await run_in_threadpool(reading.see, db, user.id, t.id, p.created_at)  # one's own post is read
    await run_in_threadpool(lambda: tell(request, db, p, t, b, new_topic=False))
    # Everyone reading the topic, the poster included, gets the post over SSE.
    html = await run_in_threadpool(partial(_told_live, request, db, p, t, b, n=0 if b.owner else t.posts + 1))
    state["realtime"].publish(f"forum.topic.{topic_id}", "post", html)
    if is_htmx(request):
        if more:  # one's own, with what one may do with it; on the topic's last page alone, for it stands at its end
            own = await run_in_threadpool(lambda: posts_html(request, db, t, b, [p], n=_numbered(request, db, b, p)))
            html, more["sent_id"] = own.get(p.id, "") if more["live"] else "", p.id
        return render(
            request,
            "forum/topic.html",
            fragment="reply",
            topic=t,
            error=None,
            body="",
            need_name=False,
            base=state["base"],
            sent=Markup(html),  # (one's own post at once, whether or not the stream is up)
            **more,
        )
    return RedirectResponse(f"{topic_url(state['base'], t)}?last=1#post-{p.id}", status_code=303)


def _with_quote(request: Request, db: Any, b: Any, answered: Any, chosen: str, body: str) -> str:
    """An answer with the words it answers over it."""
    if not body.strip():
        raise ForumError("Write something first.")
    return quoting.compose(answered, _name_on(request, db, b, answered.author_id), f"{_state(request)['base']}/p/{answered.id}", chosen, body,
                           html=body.lstrip().startswith("<") and request.app.state.nest.answered("editor.clean"), wrote=translator(request).scoped("forum")[0]("wrote"),
                           marks=bool(_state(request).get("marks")))


@router.get("/p/{post_id:int}/edit")
def edit_form(
    request: Request,
    post_id: int,
    user: CurrentUser = Depends(require_user),
    db: Database = bound(Database),
):
    p = service.post(db, post_id)
    state = _state(request)
    t = service.topic(db, p.topic_id) if p is not None else None
    if t is None or t.archived:
        raise HTTPException(404)
    b = _board_or_404(request, service.board_by_id(db, t.board_id), post=True)
    if not service.may_edit(p, user, state["edit_minutes"], _moderates(request, db, b)):
        raise to_the_step(request) if would_moderate(request, b) else HTTPException(404)
    return render(request, "forum/edit.html", fragment="edit", p=p, base=state["base"],
                  asks_why=p.author_id != user.id and asks_why(request.app.state.nest))


@router.post("/p/{post_id:int}/edit")
async def save_edit(
    request: Request,
    post_id: int,
    user: CurrentUser = Depends(require_user),
    db: Database = bound(Database),
):
    state = _state(request)
    p = await run_in_threadpool(service.post, db, post_id)
    if p is None:
        raise HTTPException(404)

    def board_of() -> Any:
        t = service.topic(db, p.topic_id)
        b = _board_or_404(request, service.board_by_id(db, t.board_id) if t else None, post=True)
        if not service.may_edit(p, user, state["edit_minutes"], _moderates(request, db, b)):
            raise to_the_step(request) if would_moderate(request, b) else HTTPException(404)
        return b

    b = await run_in_threadpool(board_of)
    form, was = await request.form(), p.body
    try:
        await run_in_threadpool(_not_muted, request, db, user, b)
        body = _body(request, str(form.get("body", "")))

        def edited() -> Any:
            moderation.keep_edit(db, p, user.id)  # its body as it was: its moderators see it
            return service.edit(db, post_id, body, user.id)

        if p.author_id == user.id:
            p = await run_in_threadpool(edited)
        else:  # a moderator, in another's words
            async with on_writing(request, user, "forum.post_edit", f"forum.post:{p.id}", p.author_id, form,
                                  words=(finding.plain(p.body), finding.plain(body)), scope=await run_in_threadpool(_scope, request, b)):
                p = await run_in_threadpool(edited)
        await run_in_threadpool(reading.see, db, user.id, p.topic_id, p.edited_at)  # one's own edit is read
    except ForumError as e:
        raise HTTPException(400, translator(request)(e.message, **e.params)) from None
    await run_in_threadpool(finding.index_posts, search_index(request), db, state["base"], [p.id])
    await run_in_threadpool(tell_named, request, db, p, b, was, user.id)
    if is_htmx(request):
        if state.get("answers"):
            html = await run_in_threadpool(lambda: posts_html(request, db, service.topic(db, p.topic_id), b, [p], n=_numbered(request, db, b, p)).get(p.id, ""))
            return Response(html, media_type="text/html")
        return Response(
            await run_in_threadpool(lambda: post_html(request, p, controls=True, board=b)),
            media_type="text/html",
        )
    t = await run_in_threadpool(service.topic, db, p.topic_id)
    return RedirectResponse(topic_url(state["base"], t), status_code=303)


def _looked_at(request: Request) -> None:
    """A topic hidden, or moved where fewer read: its open pages are looked at now (places.Followers)."""
    nest = request.app.state.nest
    if nest.answered("place.access"):
        nest.gather("place.changed", None)


@router.post("/t/{topic_id:int}/moderate")
async def moderate(
    request: Request,
    topic_id: int,
    user: CurrentUser = Depends(require_user),
    db: Database = bound(Database),
):
    was, b = await run_in_threadpool(_judged_topic, request, db, topic_id)
    form = await request.form()
    action = str(form.get("action", ""))
    if action not in service.TOPIC_ACTIONS:
        raise HTTPException(400, translator(request)("Unknown action."))
    words = (await run_in_threadpool(opening, db, was), "") if action == "hide" else None
    async with on_writing(request, user, f"forum.topic_{action}", f"forum.topic:{topic_id}", was.author_id, form,
                          asks=action in ("hide", "show"), words=words,
                          scope=await run_in_threadpool(_scope, request, b)):
        t = await run_in_threadpool(service.moderate_topic, db, topic_id, action)
        if t is None:
            raise HTTPException(404)
    if action in ("hide", "show"):  # found again, or no more
        await run_in_threadpool(
            finding.index_topic, search_index(request), db, _state(request)["base"], t.id
        )
        await run_in_threadpool(_looked_at, request)
    return RedirectResponse(topic_url(_state(request)["base"], t), status_code=303)


@router.post("/p/{post_id:int}/hide")
async def hide(
    request: Request,
    post_id: int,
    user: CurrentUser = Depends(require_user),
    db: Database = bound(Database),
):
    q = await run_in_threadpool(service.post, db, post_id)
    if q is None:
        raise HTTPException(404)
    t, b = await run_in_threadpool(_topic_and_board, db, q.topic_id)
    await run_in_threadpool(_judged, request, db, b, t.hidden, q.hidden)
    form = await request.form()
    down = str(form.get("hidden", "1")) == "1"
    scope = await run_in_threadpool(_scope, request, b)
    p = await run_in_threadpool(partial(judging.judge_post, request, db, q, user, down, form, scope=scope))
    if form.get("back") == "reports":
        return RedirectResponse(f"{_state(request)['base']}/reports", status_code=303)
    return RedirectResponse(f"{_state(request)['base']}/p/{p.id}", status_code=303)


# --- moderation (F4) ---------------------------------------------------------------------------


@router.post("/p/{post_id:int}/report")
async def report_post(
    request: Request, post_id: int, user: CurrentUser = Depends(require_user), db: Database = bound(Database)
):
    """A member shows a post to the moderators (once; never one's own)."""
    p = await run_in_threadpool(service.post, db, post_id)
    if p is None:
        raise HTTPException(404)
    _t, b = await run_in_threadpool(_topic_and_board, db, p.topic_id)
    await run_in_threadpool(lambda: _board_or_404(request, b))
    if (_t.hidden or p.hidden) and not await run_in_threadpool(_moderates, request, db, b):
        raise HTTPException(404)
    form = await request.form()
    await run_in_threadpool(moderation.report, db, post_id, user.id, str(form.get("reason", "")))
    said = translator(request)("Thank you: the moderators will look at it.")
    if is_htmx(request):
        return Response(f'<span class="muted forum-reported" role="status">{Markup.escape(said)}</span>', media_type="text/html")
    return RedirectResponse(f"{_state(request)['base']}/p/{post_id}", status_code=303)


@router.get("/reports")
def reports_page(request: Request, user: CurrentUser = Depends(require_user), db: Database = bound(Database)):
    """The posts reported, for the moderators (a board's own see their boards'); where the application has one
    page for all its reports (``reports.open``: {"href", "count"}, None for who sees to none), that one."""
    if theirs := request.app.state.nest.lookup("reports.open", request):
        return RedirectResponse(theirs["href"], status_code=303)
    mine = _looked_after(request, db, user)
    if mine is not None and not mine:
        if user.sleeps("forum.moderate"):
            raise to_the_step(request)
        raise HTTPException(404 if request.app.state.nest.answered("reports.open") else 403)
    scopes = _mute_scopes(request, db, user)
    mutes = [] if not scopes else moderation.mutes(db, None if "" in scopes else scopes)
    rows = moderation.open_reports(db, mine)
    names = names_for(request, db, None, [r["post"].author_id for r in rows])
    return render(request, "forum/reports.html", rows=rows, names=names, mutes=mutes,
                  mute_names=users_by_ids(db, [m.user_id for m in mutes]),
                  asks_why=asks_why(request.app.state.nest), judged=JUDGED,
                  base=_state(request)["base"], **bar(request, db))


@router.post("/reports/{post_id:int}/keep")
async def report_keep(
    request: Request, post_id: int, user: CurrentUser = Depends(require_user), db: Database = bound(Database)
):
    """A reported post kept as it is (its reports seen to)."""
    p = await run_in_threadpool(service.post, db, post_id)
    if p is None:
        raise HTTPException(404)
    t, b = await run_in_threadpool(_topic_and_board, db, p.topic_id)
    await run_in_threadpool(_judged, request, db, b, t.hidden, p.hidden)
    form = await request.form()
    scope = await run_in_threadpool(_scope, request, b)
    await run_in_threadpool(partial(judging.judge_post, request, db, p, user, None, form, scope=scope))
    return RedirectResponse(f"{_state(request)['base']}/reports", status_code=303)


@router.post("/t/{topic_id:int}/status")
async def topic_status(
    request: Request, topic_id: int, user: CurrentUser = Depends(require_user), db: Database = bound(Database)
):
    was, b = await run_in_threadpool(_judged_topic, request, db, topic_id)
    if not await run_in_threadpool(_gives_status, request, db, b):
        raise HTTPException(403)
    form = await request.form()
    status = str(form.get("status", ""))
    try:
        async with on_writing(request, user, "forum.topic_status", f"forum.topic:{topic_id}", was.author_id, form,
                              asks=False, before=was.status or "", after=status,
                              scope=await run_in_threadpool(_scope, request, b)):
            t = await run_in_threadpool(moderation.set_status, db, topic_id, status)
    except ForumError as e:
        raise HTTPException(400, translator(request)(e.message, **e.params)) from None
    return RedirectResponse(topic_url(_state(request)["base"], t), status_code=303)


@router.post("/t/{topic_id:int}/move")
async def topic_move(
    request: Request, topic_id: int, user: CurrentUser = Depends(require_user), db: Database = bound(Database)
):
    """A topic moved to another board of the same kind (the moderator moderating both)."""
    was, b = await run_in_threadpool(_judged_topic, request, db, topic_id)
    form = await request.form()
    to = await run_in_threadpool(service.board, db, str(form.get("to", "")))
    _not_owned(b, to)
    if to is None or to.scope != b.scope or not (await run_in_threadpool(_may, request, to))[0]:
        raise HTTPException(400, translator(request)("Choose a board to move it to."))
    await run_in_threadpool(_judged, request, db, to)
    await run_in_threadpool(_not_wider, request, db, b, to)
    async with on_writing(request, user, "forum.topic_move", f"forum.topic:{topic_id}", was.author_id, form,
                          asks=False, before=b.title, after=to.title,
                          scope=await run_in_threadpool(_scope, request, b)):
        t = await run_in_threadpool(moderation.move, db, topic_id, to.id)
    await run_in_threadpool(finding.index_topic, search_index(request), db, _state(request)["base"], topic_id)
    await run_in_threadpool(_looked_at, request)
    return RedirectResponse(topic_url(_state(request)["base"], t), status_code=303)


@router.post("/t/{topic_id:int}/merge")
async def topic_merge(
    request: Request, topic_id: int, user: CurrentUser = Depends(require_user), db: Database = bound(Database)
):
    """A topic's posts moved into another (given by its number or its address) and the topic gone. Of either, one that this
    member may not know of answers as one that is not there, whatever else is wrong."""
    import re  # noqa: PLC0415

    was, b = await run_in_threadpool(_judged_topic, request, db, topic_id)
    form = await request.form()
    m = re.search(r"(?:/t/)?(\d+)", str(form.get("into", "")))
    if m is None:
        raise HTTPException(400, translator(request)("Give the topic to merge it into (its address or number)."))
    into, to = await run_in_threadpool(_topic_and_board, db, _number(m.group(1)))
    if not (await run_in_threadpool(_may, request, to))[0] or (into.hidden and not await run_in_threadpool(_moderates, request, db, to)):
        raise HTTPException(404)
    _not_owned(b, to)
    if to.scope != b.scope:
        raise HTTPException(400, translator(request)("A topic is merged only into one of the same kind of board."))
    await run_in_threadpool(_judged, request, db, to)
    await run_in_threadpool(_not_wider, request, db, b, to)
    try:
        async with on_writing(request, user, "forum.topic_merge", f"forum.topic:{topic_id}", was.author_id, form,
                              before=was.posts, after=into.id, words=(was.title, ""),
                              scope=await run_in_threadpool(_scope, request, b)):
            t = await run_in_threadpool(moderation.merge, db, topic_id, into.id)
    except ForumError as e:
        raise HTTPException(400, translator(request)(e.message, **e.params)) from None
    await run_in_threadpool(finding.index_topic, search_index(request), db, _state(request)["base"], into.id)
    return RedirectResponse(topic_url(_state(request)["base"], t), status_code=303)


def _mute_scopes(request: Request, db: Any, user: CurrentUser) -> set[str]:
    """The parts of the site whose mutes this member sees and lifts ("": every one)."""
    if user.can("forum.mute"):
        return {""}
    if not request.app.state.nest.answered("place.access"):
        return set()
    found = [place_of(request, r.board) for r in service.boards(db, scoped=True)]
    return {p.scope for p in found if p is not None and p.judge}


@router.post("/u/{user_id:int}/mute")
async def mute_member(
    request: Request, user_id: int, user: CurrentUser = Depends(require_user), db: Database = bound(Database)
):
    """A member kept from writing in the forum for a while (from one of their posts: its board's
    moderators; anywhere: the forum's)."""
    form = await request.form()
    p = await run_in_threadpool(service.post, db, _number(form.get("post")))
    b = (await run_in_threadpool(_topic_and_board, db, p.topic_id))[1] if p is not None and p.author_id == user_id else None
    if not (user.can("forum.mute") or (b is not None and await run_in_threadpool(_moderates, request, db, b))):
        if user.sleeps("forum.mute", scopes=()) or (b is not None and await run_in_threadpool(would_moderate, request, b)):
            raise to_the_step(request)
        raise HTTPException(403)
    reason = str(form.get("why") or form.get("reason") or "")  # told to them, and kept in the log
    scope = await run_in_threadpool(_scope, request, b)
    await run_in_threadpool(partial(
        judging.stop_member, request, db, user, user_id, _number(form.get("hours")), reason, scope=scope,
        written=p.created_at if p is not None else None, judged=str(form.get("judged") or "")))
    back = f"{_state(request)['base']}/p/{p.id}" if p is not None else f"{_state(request)['base']}/reports"
    return RedirectResponse(back, status_code=303)


@router.post("/u/{user_id:int}/unmute")
async def unmute_member(
    request: Request, user_id: int, user: CurrentUser = Depends(require_user), db: Database = bound(Database)
):
    """A mute lifted (``scope``: the one that holds in that part of the site)."""
    form = await request.form()
    scope = str(form.get("scope", ""))
    scopes = await run_in_threadpool(_mute_scopes, request, db, user)
    if scope not in scopes and "" not in scopes:
        if user.sleeps("forum.mute", scopes=()) or user.sleeps("forum.moderate", scopes=[scope]):
            raise to_the_step(request)
        raise HTTPException(403)
    await run_in_threadpool(partial(judging.lift_stop, request, db, user, user_id, scope=scope, judged=str(form.get("judged") or "")))
    return RedirectResponse(f"{_state(request)['base']}/reports", status_code=303)


@router.get("/p/{post_id:int}/history")
def post_history(request: Request, post_id: int, user: CurrentUser = Depends(require_user), db: Database = bound(Database)):
    """A post's bodies before each edit, for its board's moderators."""
    p = service.post(db, post_id)
    if p is None:
        raise HTTPException(404)
    t, b = _topic_and_board(db, p.topic_id)
    _judged(request, db, b, t.hidden, p.hidden)
    return render(request, "forum/history.html", p=p, topic=t, board=b, edits=moderation.history(db, post_id),
                  base=_state(request)["base"])


# --- notices, follows, choices (F2) ------------------------------------------------------------


@router.post("/t/{topic_id:int}/follow")
async def follow_topic(request: Request, topic_id: int, user: CurrentUser = Depends(require_user), db: Database = bound(Database)):
    t, b = await run_in_threadpool(_topic_and_board, db, topic_id)
    await run_in_threadpool(lambda: _board_or_404(request, b))
    form = await request.form()
    await run_in_threadpool(notify.follow_topic, db, user.id, t.id, str(form.get("on", "1")) == "1")
    return RedirectResponse(topic_url(_state(request)["base"], t), status_code=303)


@router.post("/{slug}/follow")
async def follow_board(request: Request, slug: str, user: CurrentUser = Depends(require_user), db: Database = bound(Database)):
    b = await run_in_threadpool(service.board, db, slug)
    b = await run_in_threadpool(lambda: _board_or_404(request, b))
    form = await request.form()
    await run_in_threadpool(notify.follow_board, db, user.id, b.id, str(form.get("on", "1")) == "1")
    return RedirectResponse(f"{_state(request)['base']}/{b.slug}/", status_code=303)


@router.get("/notices")
def notices_page(request: Request, user: CurrentUser = Depends(require_user), db: Database = bound(Database)):
    """A member's notices, the newest first (those not read marked)."""
    gone = places.shut(request.app.state.nest, db, user, place_memo(request)) if _state(request).get("answers") else closed(request)
    rows = notify.notices(db, user.id, without=gone, blocked=blocked_by(request))
    names = names_for(request, db, None, [n.actor_id for n, _p, _t in rows if n.kind != "step"])
    whose = {n.id: names[n.actor_id] for n, _p, _t in rows if n.actor_id in names}
    if _state(request).get("answers"):  # (each by the name they have where it happened, as in the bell)
        whose = notice_names(request.app.state.nest, db, rows, account=_state(request)["public_names"] == "account", nameless=translator(request)("A player"))
    steps = {}
    for n, _p, _t in rows:
        if n.kind == "step":
            module, _sep, word = n.what.partition(":")
            steps[n.id] = translator(request).scoped(module)[0](word)
    return render(request, "forum/notices.html", rows=rows, names=names, whose=whose, steps=steps, base=_state(request)["base"], **bar(request, db))


@router.post("/notices")
async def notices_read(request: Request, user: CurrentUser = Depends(require_user), db: Database = bound(Database)):
    await run_in_threadpool(notify.mark_read, db, user.id)
    return RedirectResponse(f"{_state(request)['base']}/notices", status_code=303)


@router.get("/settings")
def settings_page(request: Request, user: CurrentUser = Depends(require_user), db: Database = bound(Database)):
    """A member's choices (topics followed by writing in them, the daily mail, the device) and what they follow."""
    topics, boards = notify.followed(db, user.id, closed(request))
    push_base = (request.app.state.nest.module_state.get("push") or {}).get("base")
    return render(request, "forum/settings.html", prefs=notify.prefs(db, user.id), topics=topics, boards=boards,
                  profile=community.profile(db, user.id), pictures=avatars_on(request), limits=limits_of(request),
                  error=request.query_params.get("error", ""),
                  push_base=push_base if request.app.state.nest.answered("push.schedule") else None,
                  base=_state(request)["base"], saved=request.query_params.get("saved") == "1", **bar(request, db))


@router.post("/settings")
async def settings_save(request: Request, user: CurrentUser = Depends(require_user), db: Database = bound(Database)):
    from urllib.parse import quote as q  # noqa: PLC0415

    form = await request.form()
    if form.get("part") != "profile":  # the choices (their own form)
        await run_in_threadpool(lambda: notify.save_prefs(db, user.id, auto_follow=form.get("auto_follow") == "1",
                                                          email_daily=form.get("email_daily") == "1"))
        return RedirectResponse(f"{_state(request)['base']}/settings?saved=1", status_code=303)
    await run_in_threadpool(lambda: community.save_profile(db, user.id, signature=str(form.get("signature", ""))))
    try:
        if form.get("avatar_off") == "1":
            await run_in_threadpool(lambda: community.save_profile(db, user.id, avatar="", storage=storage_of(request)))
        else:
            if avatars_on(request) and any(getattr(f, "size", 0) for f in form.getlist("avatar")):
                await run_in_threadpool(community.may_try_avatar, db, user.id, int(_state(request).get("avatar_tries") or 0))
            pics = await _pictures(request, form, "avatar", allowed=avatars_on(request))
            if pics:
                await run_in_threadpool(community.set_avatar, db, storage_of(request), user.id, pics[0], limits_of(request))
    except ForumError as e:
        said = translator(request)(e.message, **e.params)
        return RedirectResponse(f"{_state(request)['base']}/settings?error={q(said)}", status_code=303)
    return RedirectResponse(f"{_state(request)['base']}/settings?saved=1", status_code=303)


@router.post("/push")
async def push_device(request: Request, user: CurrentUser = Depends(require_user), db: Database = bound(Database)):
    """This browser told of the member's notices (its push address, subscribed with the push
    module first), or no more."""
    data = await _api_json(request)
    endpoint = str(data.get("endpoint") or "")
    if data.get("off"):
        await run_in_threadpool(notify.remove_endpoint, db, user.id, endpoint)
    else:
        await run_in_threadpool(notify.add_endpoint, db, user.id, endpoint)
    return Response('{"ok": true}', media_type="application/json")


# --- the community side (F3) -------------------------------------------------------------------


def _may_support(request: Request, db: Any, user: CurrentUser, b: Any, p: Any) -> None:
    """The thanks to an opening that gathers supporters are a vote: of who may write there, and is not muted."""
    if b.support and community.opening_of(db, p.topic_id) == p.id:
        _board_or_404(request, b, post=True)
        _not_muted(request, db, user, b)


@router.post("/p/{post_id:int}/thanks")
async def thank_post(request: Request, post_id: int, user: CurrentUser = Depends(require_user), db: Database = bound(Database)):
    """A member thanks a post, or takes it back."""
    p = await run_in_threadpool(service.post, db, post_id)
    if p is None:
        raise HTTPException(404)
    _t, b = await run_in_threadpool(_topic_and_board, db, p.topic_id)
    await run_in_threadpool(lambda: _board_or_404(request, b))
    if _t.hidden or p.hidden:
        raise HTTPException(404)
    if signs_on(request) and not await run_in_threadpool(_only_counted, db, b, p):  # (a page opened before there were signs)
        return await run_in_threadpool(_sign, request, db, user, b, p, "thanks")
    try:
        await run_in_threadpool(_may_support, request, db, user, b, p)
        now = await run_in_threadpool(community.thank, db, post_id, user.id)
    except ForumError as e:
        raise HTTPException(400, translator(request)(e.message, **e.params)) from None
    if is_htmx(request):
        counts, _mine = await run_in_threadpool(community.thanks_of, db, [post_id], user.id)
        return render(request, "forum/topic.html", fragment="thanks", p=p, thanks=counts, thanked={post_id} if now else set(),
                      base=_state(request)["base"], user=user, may_report=True)
    return RedirectResponse(f"{_state(request)['base']}/p/{post_id}", status_code=303)


# --- signs under a post (the setting ``signs``) ----------------------------------------------------


def _only_counted(db: Any, b: Any, p: Any) -> bool:
    """Whether what is put under a post is no sign: the support of its topic, or what a module's own page shows (talk)."""
    return bool(p.part) or (b.support and community.opening_of(db, p.topic_id) == p.id)


def _put_sign(request: Request, db: Any, user: CurrentUser, b: Any, p: Any, sign: str) -> str:
    """A member's sign under a post, counted among those of this minute; the one there now ("": taken back). One kept from writing
    puts none, and may take theirs back."""
    known, most = signs_on(request), int(_state(request).get("signs_per_minute") or 0)
    if _held(request, db, user, b) is not None and signs.take_back(db, p.id, user.id, sign):
        return ""
    _not_muted(request, db, user, b)
    if most > 0:
        from nest_auth import make_throttle  # noqa: PLC0415 - counted in the database, for every worker

        counter = make_throttle(db, None, most, 60)
        if counter.blocked(key := f"forum-sign|{user.id}"):
            raise ForumError("Slow down a little; try again in a minute.")
        counter.fail(key)
    return signs.put(db, p.id, user.id, sign, known)


def _sign(request: Request, db: Any, user: CurrentUser, b: Any, p: Any, sign: str) -> Response:
    said = None
    try:
        _put_sign(request, db, user, b, p, sign)
    except ForumError as e:
        said = translator(request)(e.message, **e.params)
        if not is_htmx(request):
            raise HTTPException(400, said) from None
    if is_htmx(request):
        return render(request, "forum/topic.html", fragment="signs", p=p, base=_state(request)["base"], sign_error=said, **_post_extras(request, db, b, [p], user))
    return RedirectResponse(f"{_state(request)['base']}/p/{p.id}", status_code=303)


def _signed_post(request: Request, db: Any, post_id: int) -> tuple[Any, Any]:
    """A post with signs under it, and its board, for who may read it; 404 for all else."""
    p = service.post(db, post_id)
    if p is None or not signs_on(request):
        raise HTTPException(404)
    t, b = _topic_and_board(db, p.topic_id)
    _board_or_404(request, b)
    if t.hidden or p.hidden or _only_counted(db, b, p):
        raise HTTPException(404)
    return p, b


@router.post("/p/{post_id:int}/sign")
async def sign_post(request: Request, post_id: int, user: CurrentUser = Depends(require_user), db: Database = bound(Database)):
    """A member's sign under a post (``sign``): another takes its place, the same again takes it back."""
    p, b = await run_in_threadpool(_signed_post, request, db, post_id)
    form = await request.form()
    return await run_in_threadpool(_sign, request, db, user, b, p, str(form.get("sign", ""))[:20])


@router.get("/p/{post_id:int}/signs")
def who_signed(request: Request, post_id: int, db: Database = bound(Database)):
    """Whose the signs under a post are: for an account that may read it, without those it blocked."""
    p, b = _signed_post(request, db, post_id)
    user = current_user(request)
    if user is None:
        raise HTTPException(404)
    named, unnamed = signs.who(db, p.id, blocked_by(request))
    names = names_for(request, db, b, [uid for _s, uid in named])
    return render(request, "forum/signs.html", fragment="who", p=p, named=[(s, uid) for s, uid in named if uid in names], unnamed=unnamed, names=names,
                  sign_names=signs.NAMES, icons=icons_for(request, b, [uid for _s, uid in named]), profiles_shown=profiles_shown(request, b), base=_state(request)["base"])


@router.post("/t/{topic_id:int}/support")
async def support_topic(request: Request, topic_id: int, user: CurrentUser = Depends(require_user), db: Database = bound(Database)):
    """A member supports a topic of a board that gathers supporters (on=1), or no longer does (on=0)."""
    t, b = await run_in_threadpool(_topic_and_board, db, topic_id)
    await run_in_threadpool(lambda: _board_or_404(request, b, post=True))
    if not b.support or t.hidden:
        raise HTTPException(404)
    form = await request.form()
    try:
        await run_in_threadpool(_not_muted, request, db, user, b)
        await run_in_threadpool(community.support, db, topic_id, user.id, str(form.get("on", "1")) == "1")
    except ForumError as e:
        raise HTTPException(400, translator(request)(e.message, **e.params)) from None
    return RedirectResponse(topic_url(_state(request)["base"], t), status_code=303)


@router.post("/t/{topic_id:int}/vote")
async def poll_vote(request: Request, topic_id: int, user: CurrentUser = Depends(require_user), db: Database = bound(Database)):
    t, b = await run_in_threadpool(_topic_and_board, db, topic_id)
    await run_in_threadpool(lambda: _board_or_404(request, b, post=True))
    if t.hidden:
        raise HTTPException(404)
    form = await request.form()
    try:
        await run_in_threadpool(_not_muted, request, db, user, b)
        await run_in_threadpool(community.vote, db, topic_id, user.id, _number(form.get("option")))
    except ForumError as e:
        raise HTTPException(400, translator(request)(e.message, **e.params)) from None
    # (voted on another page of the site: back to it)
    return RedirectResponse(local_path(str(form.get("back") or ""), topic_url(_state(request)["base"], t)), status_code=303)


def _poll_of(request: Request, db: Any, user: CurrentUser, topic_id: int) -> Any:
    """The topic of a poll to change: for its moderators, and for its author while they may write there."""
    t, b = _topic_and_board(db, topic_id)
    if not _moderates(request, db, b):
        read, write = _may(request, b)
        if not read or (t.author_id == user.id and (t.hidden or not write)):
            raise HTTPException(404)
        if t.author_id != user.id or b.owner:
            raise to_the_step(request) if would_moderate(request, b) else HTTPException(403)
        try:
            _not_muted(request, db, user, b)
        except ForumError as e:
            raise HTTPException(400, translator(request)(e.message, **e.params)) from None
    return t


def _scope_of(request: Request, db: Any, t: Any) -> str:
    """The part of the site a topic's board is in, for the log (``_scope``)."""
    return _scope(request, service.board_by_id(db, t.board_id))


@router.post("/t/{topic_id:int}/poll")
async def poll_close(request: Request, topic_id: int, user: CurrentUser = Depends(require_user), db: Database = bound(Database)):
    """A poll closed (or opened again) by its topic's author or a moderator."""
    t = await run_in_threadpool(_poll_of, request, db, user, topic_id)
    form = await request.form()
    closed = str(form.get("closed", "1")) == "1"
    if t.author_id == user.id:
        await run_in_threadpool(community.close_poll, db, topic_id, closed)
    else:
        async with on_writing(request, user, "forum.poll_close" if closed else "forum.poll_open", f"forum.topic:{t.id}",
                              t.author_id, form, asks=False, scope=await run_in_threadpool(_scope_of, request, db, t)):
            await run_in_threadpool(community.close_poll, db, topic_id, closed)
    return RedirectResponse(topic_url(_state(request)["base"], t), status_code=303)


def _last_day(request: Request, p: Any) -> str:
    """The last day of a poll, by the site's clock ("" when it has none)."""
    from datetime import UTC, timedelta  # noqa: PLC0415

    if not p or p["ends_at"] is None:
        return ""
    zone = getattr(request.app.state.nest, "timezone", None) or UTC
    return ((p["ends_at"] - timedelta(seconds=1)).replace(tzinfo=UTC).astimezone(zone)).date().isoformat()


@router.get("/t/{topic_id:int}/poll/edit")
def poll_edit_page(request: Request, topic_id: int, user: CurrentUser = Depends(require_user), db: Database = bound(Database)):
    """The poll's question and choices, to edit (its topic's author or a moderator)."""
    t = _poll_of(request, db, user, topic_id)
    p = community.poll(db, topic_id, None)
    if p is None:
        raise HTTPException(404)
    return render(request, "forum/poll_edit.html", topic=t, poll=p, base=_state(request)["base"], ends=_last_day(request, p),
                  free=max(0, community.OPTIONS_MOST - len(p["options"])), most=community.OPTIONS_MOST,
                  asks_why=t.author_id != user.id and asks_why(request.app.state.nest))


@router.post("/t/{topic_id:int}/poll/edit")
async def poll_edit(request: Request, topic_id: int, user: CurrentUser = Depends(require_user), db: Database = bound(Database)):
    """A poll edited: its question, its choices' words, choices added or (no one chose them) removed."""
    t = await run_in_threadpool(_poll_of, request, db, user, topic_id)
    form = await request.form()
    texts = {int(k[7:]): str(v) for k, v in form.items() if k.startswith("option_") and k[7:].isdigit()}
    removed = {int(str(v)) for v in form.getlist("remove") if str(v).isdigit()}
    try:
        was_on = await run_in_threadpool(community.poll, db, topic_id, None)
        day = str(form.get("ends") or "")
        ends = False if "ends" not in form or day == _last_day(request, was_on) else _ends(request, day)
        edited = (community.edit_poll, db, topic_id, str(form.get("question", "")), texts, removed,
                  [str(x) for x in form.getlist("new_option")], ends)
        if t.author_id == user.id:
            await run_in_threadpool(*edited)
        else:
            was = await run_in_threadpool(community.poll_words, db, topic_id)
            async with on_writing(request, user, "forum.poll_edit", f"forum.topic:{t.id}", t.author_id, form,
                                  words=(was, ""), scope=await run_in_threadpool(_scope_of, request, db, t)):
                await run_in_threadpool(*edited)
    except ForumError as e:
        p = await run_in_threadpool(community.poll, db, topic_id, None)
        return render(request, "forum/poll_edit.html", status_code=400, topic=t, poll=p, base=_state(request)["base"], ends=str(form.get("ends") or ""),
                      free=max(0, community.OPTIONS_MOST - len((p or {}).get("options") or [])), most=community.OPTIONS_MOST,
                      asks_why=t.author_id != user.id and asks_why(request.app.state.nest),
                      problem=translator(request)(e.message, **e.params))
    return RedirectResponse(topic_url(_state(request)["base"], t), status_code=303)


def _write_to(request: Request, user_id: int) -> str | None:
    """Where the reader writes to this member, when a module lets members write to each other (people.write)."""
    user = current_user(request)
    return request.app.state.nest.lookup("people.write", user_id) if user is not None and user.id != user_id else None


@router.get("/u/{user_id:int}")
def member_page(request: Request, user_id: int, db: Database = bound(Database)):
    """A member's profile on the forum (where posts show the accounts' own names): their name,
    picture and line, what they wrote, the thanks they had, their latest topics."""
    _readable(request)
    if _state(request).get("public_names") != "account" or names_only(request):
        raise HTTPException(404)
    found = names_for(request, db, None, [user_id])
    if user_id not in found:
        raise HTTPException(404)
    topics = [t for t, _b in finding.activity(db, "mine", user_id=user_id, page=1, per_page=10, without=closed(request))[0]]
    return render(request, "forum/profile.html", member=found[user_id], signs_on=bool(signs_on(request)), marks=marks_of(request, None, [user_id]), icon=icons_for(request, None, [user_id]).get(user_id), write_to=_write_to(request, user_id), profile=community.profile(db, user_id),
                  stats=community.stats(db, user_id, closed(request)), topics=topics, base=_state(request)["base"], **bar(request, db))


# --- a JSON face, for an application drawing the forum its own way (F5: a game's assemblies) ---


def _iso(when: Any) -> str:
    from datetime import UTC  # noqa: PLC0415

    return when.replace(tzinfo=UTC).isoformat() if when is not None else ""


@router.get("/api/b/{slug}")
def api_board(request: Request, slug: str, db: Database = bound(Database)):
    """A board's topics, as data (the newest first, pinned first); what this member may do."""
    from fastapi.responses import JSONResponse  # noqa: PLC0415

    b = _board_or_404(request, service.board(db, slug))
    user = current_user(request)
    moderating = _moderates(request, db, b)
    page, per_page = _page(request), _state(request)["topics_per_page"]
    rows, total = service.topics(db, b.id, page=page, per_page=per_page, include_hidden=moderating)
    names = names_for(request, db, b, [t.author_id for t in rows] + [t.last_author_id for t in rows if t.last_author_id])
    unread = reading.unread(db, user.id, rows) if user else set()
    label = lambda uid: names[uid].label if uid in names else "?"  # noqa: E731
    supporters = community.supporters(db, [t.id for t in rows])[0] if b.support else {}
    may_post = _may(request, b)[1]
    return JSONResponse({
        "board": {"slug": b.slug, "title": b.title, "description": b.description, "archived": service.archived_in(db, b),
                  "notice": b.notice, "support": b.support},
        "may_start": bool(user and may_post and not b.locked and (not b.staff_topics or moderating)),
        "may_read_only": bool(user and not may_post),
        "page": page, "pages": max(1, math.ceil(total / per_page)),
        "topics": [{"id": t.id, "title": t.title, "status": t.status, "pinned": t.pinned, "locked": t.locked,
                    "replies": max(0, t.posts - 1), "author": label(t.author_id), "last_at": _iso(t.last_post_at),
                    "last_author": label(t.last_author_id) if t.last_author_id else "", "unread": t.id in unread, "supporters": supporters.get(t.id, 0)}
                   for t in rows],
    }, headers={"cache-control": "no-store"})


@router.get("/api/t/{topic_id:int}")
def api_topic(request: Request, topic_id: int, db: Database = bound(Database)):
    """A topic's posts, as data (the page asked, else the last), their bodies as cleaned HTML."""
    from fastapi.responses import JSONResponse  # noqa: PLC0415

    state = _state(request)
    user = current_user(request)
    t, b0 = _topic_and_board(db, topic_id)
    moderating = _moderates(request, db, b0)
    if t.hidden and not moderating:
        raise HTTPException(404)
    b = _board_or_404(request, b0)
    per_page = state["posts_per_page"]
    _r, total = service.posts(db, t.id, page=1, per_page=1, include_hidden=moderating)
    pages = max(1, math.ceil(total / per_page))
    page = min(_page(request), pages) if "page" in request.query_params else pages
    rows, _ = service.posts(db, t.id, page=page, per_page=per_page, include_hidden=moderating)
    if user is not None and rows:
        reading.see(db, user.id, t.id, max(p.edited_at or p.created_at for p in rows))
        notify.read_post(db, user.id, [p.id for p in rows])
    names = names_for(request, db, b, [p.author_id for p in rows])
    counts, mine = community.thanks_of(db, [p.id for p in rows], user.id if user else None)
    text = request.app.state.nest.templates.filters["forum_text"]
    quoted = _answers(request, db, t, b, rows, False, names=names).get("quoted")
    named = _named(request, db, b, [p.body for p in rows], user.id if user else 0)
    return JSONResponse({
        "topic": {"id": t.id, "title": t.title, "status": t.status, "locked": t.locked, "archived": t.archived,
                  "board": b.slug, "board_title": b.title},
        "may_post": bool(user and _may(request, b)[1] and not t.locked and not t.archived),
        "page": page, "pages": pages,
        "posts": [{"id": p.id, "n": (page - 1) * per_page + i + 1, "author": names[p.author_id].label if p.author_id in names else "?",
                   "mine": bool(user and p.author_id == user.id), "at": _iso(p.created_at), "edited": p.edited_at is not None,
                   "hidden": p.hidden, "html": str(text(p.body, quoted, named)), "thanks": int(counts.get(p.id, 0)), "thanked": p.id in mine}
                  for i, p in enumerate(rows)],
    }, headers={"cache-control": "no-store"})


async def _api_json(request: Request) -> dict[str, Any]:
    """What was sent, as data; 400 for anything else, an ordinary form too (read already, for its token: RuntimeError)."""
    try:
        data = await request.json()
    except (ValueError, RuntimeError):
        data = None
    if not isinstance(data, dict):
        raise HTTPException(400)
    return data


def _api_error(request: Request, e: ForumError) -> Response:
    from fastapi.responses import JSONResponse  # noqa: PLC0415

    return JSONResponse({"error": translator(request)(e.message, **e.params)}, status_code=400)


@router.post("/api/t/{topic_id:int}/reply")
async def api_reply(request: Request, topic_id: int, user: CurrentUser = Depends(require_user), db: Database = bound(Database)):
    """A reply, as data (plain text, or the editor's HTML cleaned): the same checks as the page's."""
    from fastapi.responses import JSONResponse  # noqa: PLC0415

    state = _state(request)
    data = await _api_json(request)
    t, b = await run_in_threadpool(_topic_and_board, db, topic_id)
    b = await run_in_threadpool(lambda: _board_or_404(request, b, post=True))
    try:
        if needs_name(request, b, user):
            raise ForumError("Choose the name you post under first.")
        await run_in_threadpool(service.not_too_many, db, user.id, state["posts_per_minute"])
        await run_in_threadpool(_not_muted, request, db, user, b)
        p = await run_in_threadpool(service.reply, db, topic_id, user.id, _body(request, str(data.get("body", ""))),
                                    per_minute=state["posts_per_minute"])
    except ForumError as e:
        return _api_error(request, e)
    html = await run_in_threadpool(partial(_told_live, request, db, p, t, b, n=t.posts + 1))
    state["realtime"].publish(f"forum.topic.{topic_id}", "post", html)
    await run_in_threadpool(finding.index_posts, search_index(request), db, state["base"], [p.id])
    await run_in_threadpool(reading.see, db, user.id, t.id, p.created_at)
    await run_in_threadpool(lambda: tell(request, db, p, t, b, new_topic=False))
    return JSONResponse({"post": p.id})


@router.post("/api/b/{slug}/new")
async def api_new_topic(request: Request, slug: str, user: CurrentUser = Depends(require_user), db: Database = bound(Database)):
    """A new topic, as data: the same checks as the page's."""
    from fastapi.responses import JSONResponse  # noqa: PLC0415

    state = _state(request)
    data = await _api_json(request)
    b = await run_in_threadpool(service.board, db, slug)
    b = await run_in_threadpool(lambda: _board_or_404(request, b, post=True))
    _not_owned(b)
    try:
        if b.staff_topics and not await run_in_threadpool(_moderates, request, db, b):
            raise ForumError("Only its moderators start topics here.")
        if needs_name(request, b, user):
            raise ForumError("Choose the name you post under first.")
        await run_in_threadpool(service.not_too_many, db, user.id, state["posts_per_minute"])
        await run_in_threadpool(_not_muted, request, db, user, b)
        t, p = await run_in_threadpool(service.start_topic, db, b, user.id, str(data.get("title", "")),
                                       _body(request, str(data.get("body", ""))), per_minute=state["posts_per_minute"])
    except ForumError as e:
        return _api_error(request, e)
    await run_in_threadpool(finding.index_posts, search_index(request), db, state["base"], [p.id])
    await run_in_threadpool(lambda: tell(request, db, p, t, b, new_topic=True))
    return JSONResponse({"topic": t.id})


@router.post("/api/p/{post_id:int}/thanks")
async def api_thanks(request: Request, post_id: int, user: CurrentUser = Depends(require_user), db: Database = bound(Database)):
    from fastapi.responses import JSONResponse  # noqa: PLC0415

    p = await run_in_threadpool(service.post, db, post_id)
    if p is None:
        raise HTTPException(404)
    _t, b = await run_in_threadpool(_topic_and_board, db, p.topic_id)
    await run_in_threadpool(lambda: _board_or_404(request, b))
    if _t.hidden or p.hidden:
        raise HTTPException(404)
    try:
        if signs_on(request) and not await run_in_threadpool(_only_counted, db, b, p):
            now = await run_in_threadpool(_put_sign, request, db, user, b, p, "thanks") == "thanks"
        else:
            await run_in_threadpool(_may_support, request, db, user, b, p)
            now = await run_in_threadpool(community.thank, db, post_id, user.id)
    except ForumError as e:
        return _api_error(request, e)
    counts, _m = await run_in_threadpool(community.thanks_of, db, [post_id], user.id)
    return JSONResponse({"thanked": now, "thanks": int(counts.get(post_id, 0))})
