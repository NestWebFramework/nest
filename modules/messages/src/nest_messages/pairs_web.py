"""The pages of conversations of two (the setting ``pairs``), in place of the others (web.py): one's
conversations, one with a member (``/with/<their number>``), whom one lets write, and what the moderators
were shown. They work without scripts; talk.js brings what is new.

The live channel of an account (messages.user.<number>) says only that there is something new and with
whom: the page then asks for it, as its reader. Every page is for its reader alone and kept nowhere.

With the setting ``replies`` a message may answer another (``?answer=<its number>`` shows it above the writing box),
and one alone may be deleted from one's own copy. A page then asks what the quoted line may show at each showing.
``grouped`` puts the messages one writes in a row under one head, and a line over each day (grouping.py); ``smileys`` shows
typed faces as emoji. Without them the pages are as they were."""

from __future__ import annotations

import json
from collections.abc import Callable
from datetime import UTC, datetime
from functools import partial
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import JSONResponse, RedirectResponse, Response
from nest_auth import (
    ActRefused,
    CurrentUser,
    act,
    active_user,
    by_rank,
    find_person,
    icons_of,
    known_as,
    may_judge,
    place_words,
    require,
    require_user,
    users_by_ids,
)
from nest_db import Database
from starlette.concurrency import run_in_threadpool

from nest import bound, render, translator
from nest.host import module_state
from nest.text import only_emoji, smileys, unmarked
from nest_messages import grouping, pairs, service
from nest_messages.service import MessageError

router = APIRouter()
moderator = require("messages.judge")
admin = APIRouter(dependencies=[Depends(moderator)])
MOST = 2**31 - 1  # a number, as the databases keep it
LAST = 120  # signs of a conversation's last message, in the list
PRIVATE = {"Cache-Control": "private, no-store"}


def _state(request: Request) -> dict[str, Any]:
    return module_state(request, "messages")


def _say(request: Request) -> Any:
    return translator(request).scoped("messages")[0]


def _page(request: Request, template: str, *, status: int = 200, **values: Any) -> Response:
    state, now = _state(request), datetime.now(UTC)
    faces, marks = bool(state["smileys"]), bool(state["marks"])
    values.setdefault("replies", False)
    if state["grouped"] and "lines" in values:
        values["places"] = grouping.places(values["lines"], zone=request.app.state.nest.timezone, now=now, say=_say(request), new=values.get("new"))
    values |= {"grouped": state["grouped"], "faces": faces, "marking": marks, "plain": partial(_plain, faces=faces, marks=marks), "alone": _alone if faces else _never,
               "short": partial(pairs.first_words, most=LAST, faces=faces, marks=marks)}  # fmt: skip
    return render(request, f"messages/{template}", status_code=status, headers=PRIVATE, base=state["base"], now=now, **values)


def _plain(body: str, *, faces: bool, marks: bool) -> str:
    """A message's words alone, where it is a line among others."""
    body = smileys(body) if faces else body
    return unmarked(body) if marks else body


def _alone(body: str) -> bool:
    """Whether a message is nothing but one to three emoji, as it is shown."""
    return only_emoji(smileys(body))


def _never(_body: str) -> bool:
    return False


def _json(data: Any, status: int = 200) -> JSONResponse:
    return JSONResponse(data, status_code=status, headers=PRIVATE)


def _number(text: Any) -> int:
    text = str(text or "")
    return n if text.isascii() and text.isdigit() and len(text) <= 10 and (n := int(text)) <= MOST else 0


def _names(nest: Any, db: Any, ids: set[int]) -> dict[int, str]:
    """The names shown now; never an email. An account that is gone has none."""
    return {uid: u.name or "?" for uid, u in known_as(nest, db, sorted(i for i in ids if i)).items()}


def _other(request: Request, db: Any, user: CurrentUser, other_id: int) -> tuple[pairs.Talk | None, str]:
    """The conversation with this member (None: none yet) and their name; 404 when there is nobody, or no
    member with a name one could write to."""
    if other_id == user.id or not 0 < other_id <= MOST:
        raise HTTPException(404)
    found, t = users_by_ids(db, [other_id]).get(other_id), pairs.between(db, user.id, other_id)
    name = _names(request.app.state.nest, db, {other_id}).get(other_id, "?")
    if found is None or (t is None and (name == "?" or active_user(db, other_id) is None)):
        raise HTTPException(404)
    return t, name


# --- whether one may write -------------------------------------------------------------------------


def _own_bar(nest: Any, question: str, user_id: int, locale: str) -> str:
    """Why the application keeps this member from writing, in the page's language; "" when it does not."""
    return place_words(nest.lookup(question, user_id) or "", locale) if nest.answered(question) else ""


def refusal(nest: Any, db: Any, user_id: int, other_id: int, name: str, locale: str) -> MessageError | None:
    """Why this member may not write to the other now, or None. First what is their own; what is the
    other's comes last and always in the same words: blocked, or not among those they let write."""
    state = nest.module_state["messages"]
    if said := _own_bar(nest, "messages.may_write", user_id, locale):
        return MessageError("{said}", said=said)
    mine, theirs = pairs.blocks(db, user_id, other_id)
    if mine:
        return MessageError("You blocked {name}. To write to them, take the block off first.", name=name)
    let = True
    if not pairs.answered(db, user_id, other_id):  # a conversation begun, or not answered yet
        if said := _own_bar(nest, "messages.may_start", user_id, locale):
            return MessageError("{said}", said=said)
        if (most := state["new_per_day"]) and pairs.between(db, user_id, other_id) is None and pairs.begun_lately(db, user_id) >= most:
            return MessageError("You have begun many conversations today; try again tomorrow.")
        let = _lets(nest, db, other_id, user_id)
    if theirs or not let or active_user(db, other_id) is None:
        return MessageError("{name} does not take messages from you now.", name=name)
    return None


def _lets(nest: Any, db: Any, user_id: int, who: int) -> bool:
    """Whether a member lets another write to them first."""
    chosen = pairs.choice(db, user_id, nest.module_state["messages"]["who_default"])
    if chosen == pairs.CIRCLE:
        return nest.lookup("messages.circle", {"user": user_id, "other": who}) is True
    return chosen == pairs.ANYONE


def _send(request: Request, db: Any, user: CurrentUser, other_id: int, name: str, body: str, reply_to: int = 0) -> Any:
    nest, state = request.app.state.nest, _state(request)
    body = pairs.text(body)
    if no := refusal(nest, db, user.id, other_id, name, translator(request).locale):
        raise no
    if service.sent_recently(db, user.id) >= state["per_hour"]:
        raise MessageError("You have sent many messages this hour; try again later.")
    m = pairs.write(db, user.id, other_id, body, reply_to if state["replies"] else 0)
    tell(nest, user.id, other_id)
    tell(nest, other_id, user.id)
    nest.gather("messages.delivered", {  # (without what was written)
        "conversation": m.conversation_id, "sender": user.id, "sender_name": user.name, "subject": "", "recipients": [other_id],
        "arrives_at": None, "url": f"{state['base']}/with/{user.id}"})  # fmt: skip
    return m


def tell(nest: Any, user_id: int, other_id: int, again: bool = False, gone: int = 0) -> None:
    """The member's open pages: something is new in the conversation with the other (``again``: something
    in it is no longer as it was; ``gone``: the number of one they deleted). What it is they ask for themselves."""
    tell_pages(nest.module_state["messages"]["realtime"], user_id, other_id, again, gone)


def tell_pages(realtime: Any, user_id: int, other_id: int, again: bool = False, gone: int = 0) -> None:
    channel = f"messages.user.{user_id}"
    if realtime.listening(channel):
        realtime.publish(channel, "talk", json.dumps({"with": other_id, "again": again} | ({"gone": gone} if gone else {})))


# --- one's conversations ----------------------------------------------------------------------------


@router.get("/")
def inbox(
    request: Request, before: int = Query(0, ge=0, le=MOST), user: CurrentUser = Depends(require_user), db: Database = bound(Database)
):
    rows, more = pairs.talks(db, user.id, before)
    names = _names(request.app.state.nest, db, {r.talk.other or 0 for r in rows})
    return _page(request, "talks.html", rows=rows, names=names, icons=icons_of(request, names), more=rows[-1].last.id if more else 0, before=before, me=user,
                 most=pairs.MOST - 1)  # fmt: skip


@router.get("/unread")
def unread(user: CurrentUser = Depends(require_user), db: Database = bound(Database)):
    return _json({"unread": pairs.unread(db, user.id)})


@router.get("/new")
def new(request: Request, to: str = Query("", max_length=120), user: CurrentUser = Depends(require_user)):
    return _page(request, "begin.html", to=to, typed="", error="")


@router.post("/new")
async def begin(request: Request, user: CurrentUser = Depends(require_user), db: Database = bound(Database)):
    form = await request.form(max_files=0, max_fields=5)
    return await run_in_threadpool(_begin, request, db, user, str(form.get("to", ""))[:120], str(form.get("body", "")))


def _begin(request: Request, db: Any, user: CurrentUser, to: str, body: str) -> Response:
    try:
        if not to.strip():
            raise MessageError("Say whom you are writing to.")
        found = find_person(request.app.state.nest, db, to, email=False)
        if found is None:
            raise MessageError("Nobody here is called “{name}”.", name=to.strip())
        if found.id == user.id:
            raise MessageError("Write to someone other than yourself.")
        _send(request, db, user, found.id, found.name or "?", body)
    except MessageError as e:
        return _page(request, "begin.html", status=400, to=to, typed=body, error=_say(request)(e.message, **e.params))
    return RedirectResponse(f"{_state(request)['base']}/with/{found.id}#last", status_code=303)


# --- whom one lets write, and whom one blocked (before the conversations' addresses) --------------------


@router.get("/settings")
def settings(request: Request, user: CurrentUser = Depends(require_user), db: Database = bound(Database)):
    nest = request.app.state.nest
    found = [b.blocked_id for b in service.blocked(db, user.id)]
    names = _names(nest, db, set(found))
    return _page(
        request, "choices.html", who=pairs.choice(db, user.id, _state(request)["who_default"]),
        choices=[c for c in pairs.CHOICES if c != pairs.CIRCLE or nest.answered("messages.circle")],
        blocked=sorted(names.items(), key=lambda x: x[1].casefold()), saved=request.query_params.get("saved") == "1",
    )  # fmt: skip


@router.post("/settings")
async def settings_save(request: Request, user: CurrentUser = Depends(require_user), db: Database = bound(Database)):
    form = await request.form(max_files=0, max_fields=5)
    try:
        await run_in_threadpool(pairs.choose, db, user.id, str(form.get("who", "")))
    except MessageError as e:
        raise HTTPException(400, _say(request)(e.message)) from None
    return RedirectResponse(f"{_state(request)['base']}/settings?saved=1", status_code=303)


@router.post("/block")
async def block(request: Request, user: CurrentUser = Depends(require_user), db: Database = bound(Database)):
    """A member blocked, or taken back (``on=0``)."""
    form = await request.form(max_files=0, max_fields=5)
    who, on = _number(form.get("user")), str(form.get("on", "1")) != "0"
    if not who or who == user.id:
        raise HTTPException(400)

    def run() -> None:
        if on and not users_by_ids(db, [who]):
            raise HTTPException(404)
        service.block(db, user.id, who, on)
        # the application may keep one list of them for all its modules
        request.app.state.nest.gather("messages.blocked", {"user_id": user.id, "other_id": who, "on": on})

    await run_in_threadpool(run)
    base = _state(request)["base"]
    return RedirectResponse(f"{base}/with/{who}" if form.get("back") == "talk" else f"{base}/settings", status_code=303)


# --- a conversation ---------------------------------------------------------------------------------


@router.get("/with/{other_id:int}")
def conversation(
    request: Request, other_id: int, before: int = Query(0, ge=0, le=MOST), answer: str = Query(""), around: str = Query(""),
    user: CurrentUser = Depends(require_user), db: Database = bound(Database),
):  # fmt: skip
    return _conversation(request, db, user, other_id, before, answer=_number(answer), around=_number(around))


def _conversation(request: Request, db: Any, user: CurrentUser, other_id: int, before: int = 0, *, status: int = 200,
                  error: str = "", typed: str = "", answer: int = 0, around: int = 0) -> Response:  # fmt: skip
    """``answer``: the message whose words stand above the writing box; ``around``: the page this one is on."""
    t, name = _other(request, db, user, other_id)
    no = refusal(request.app.state.nest, db, user.id, other_id, name, translator(request).locale)
    values: dict[str, Any] = {"lines": [], "older": False, "new": None}
    if _state(request)["replies"]:
        if t is not None and around and not before:
            before = pairs.around_id(db, t, around)
        values |= {"answering": pairs.quotes(db, t, [answer], faces=_state(request)["smileys"], marks=_state(request)["marks"]).get(answer) if t is not None and answer and not before else None}
    if t is not None:
        values |= _lines(db, t, user, before)
    values |= _quoted(request, db, t, user, values["lines"])
    return _page(
        request, "talk.html", status=status, other=other_id, name=name, icon=icons_of(request, [other_id]).get(other_id), me=user, me_id=user.id, before=before, **values,
        blocked=pairs.blocks(db, user.id, other_id)[0], refused=_say(request)(no.message, **no.params) if no else "",
        error=error, typed=typed, max_length=service.MAX_BODY, address=f"{_state(request)['base']}/with/{other_id}",
    )  # fmt: skip


def _lines(db: Any, t: pairs.Talk, user: CurrentUser, before: int = 0) -> dict[str, Any]:
    """The last messages of one's copy, now read; ``new``: the first not seen until now."""
    lines, older = pairs.messages(db, t, before=before)
    new = None
    if lines and not before:
        new = next((m.id for m in lines if m.id > t.read_id and m.sender_id != user.id), None)
        pairs.read(db, t, user.id, lines[-1].id)
    return {"lines": lines, "older": older, "new": new}


def _quoted(request: Request, db: Any, t: pairs.Talk | None, user: CurrentUser, lines: list[Any]) -> dict[str, Any]:
    """With ``replies``, what these lines show of those they answer, from the reader's own copy as it is now; ``here``:
    the numbers on the page itself; ``latest``: the last one of the other's."""
    if not _state(request)["replies"]:
        return {}
    found = pairs.quotes(db, t, [m.reply_to for m in lines if m.reply_to], faces=_state(request)["smileys"], marks=_state(request)["marks"]) if t is not None else {}
    latest = next((m.id for m in reversed(lines) if m.sender_id != user.id and not m.hidden), 0)
    return {"replies": True, "quotes": found, "here": {m.id for m in lines}, "latest": latest}


@router.get("/with/{other_id:int}/lines")
def lines(
    request: Request, other_id: int, after: int = Query(0, ge=0, le=MOST), user: CurrentUser = Depends(require_user),
    db: Database = bound(Database),
):  # fmt: skip
    """For the script: the messages after one, as the page shows them. Seen only once the page says so."""
    t, name = _other(request, db, user, other_id)
    found = pairs.messages(db, t, after=after)[0] if t is not None else []
    quoted = _quoted(request, db, t, user, found)
    if quoted:  # which of them the page has already, and which is the last, its script knows
        quoted |= {"here": set(), "latest": 0}
    return _page(request, "_lines.html", lines=found, new=None, me_id=user.id, name=name, address=f"{_state(request)['base']}/with/{other_id}", **quoted)


@router.post("/with/{other_id:int}")
async def write(request: Request, other_id: int, user: CurrentUser = Depends(require_user), db: Database = bound(Database)):
    form = await request.form(max_files=0, max_fields=5)
    return await run_in_threadpool(_write, request, db, user, other_id, str(form.get("body", "")), _number(form.get("reply_to")))


def _write(request: Request, db: Any, user: CurrentUser, other_id: int, body: str, reply_to: int = 0) -> Response:
    _t, name = _other(request, db, user, other_id)
    script = "application/json" in request.headers.get("accept", "")
    try:
        m = _send(request, db, user, other_id, name, body, reply_to)
    except MessageError as e:
        said = _say(request)(e.message, **e.params)
        if script:
            return _json({"error": said} | ({"gone": reply_to} if isinstance(e, pairs.Gone) else {}), 400)
        return _conversation(request, db, user, other_id, status=400, error=said, typed=body, answer=reply_to)
    return _json({"id": m.id}) if script else RedirectResponse(f"{_state(request)['base']}/with/{other_id}#last", status_code=303)


@router.post("/with/{other_id:int}/read")
async def read(request: Request, other_id: int, user: CurrentUser = Depends(require_user), db: Database = bound(Database)):
    """The conversation's page, open and looked at, has shown its messages so far."""
    upto = _number((await request.form(max_files=0, max_fields=5)).get("upto"))

    def run() -> int:
        t, _name = _other(request, db, user, other_id)
        if t is not None and upto:
            pairs.read(db, t, user.id, upto)
        return pairs.unread(db, user.id)

    return _json({"unread": await run_in_threadpool(run)})


@router.post("/with/{other_id:int}/delete")
async def delete(request: Request, other_id: int, user: CurrentUser = Depends(require_user), db: Database = bound(Database)):
    """One's own copy deleted, up to the last message the page showed."""
    form = await request.form(max_files=0, max_fields=5)
    upto = _number(form.get("upto"))
    if form.get("sure") != "1":
        raise HTTPException(400)

    def run() -> None:
        t, _name = _other(request, db, user, other_id)
        if t is not None:
            pairs.clear(db, t, user.id, upto)
            tell(request.app.state.nest, user.id, other_id, again=True)

    await run_in_threadpool(run)
    return RedirectResponse(f"{_state(request)['base']}/", status_code=303)


@router.post("/with/{other_id:int}/delete/{message_id:int}")
def drop(request: Request, other_id: int, message_id: int, user: CurrentUser = Depends(require_user), db: Database = bound(Database)):
    """One message deleted from one's own copy (``replies``). A script is answered with its number."""
    t, _name = _other(request, db, user, other_id)
    return _drop(request, db, t, user, message_id, f"{_state(request)['base']}/with/{other_id}")


def _drop(request: Request, db: Any, t: pairs.Talk | None, user: CurrentUser, message_id: int, address: str) -> Response:
    before = pairs.drop(db, t, user.id, message_id) if _state(request)["replies"] and t is not None and 0 < message_id <= MOST else None
    if t is None or before is None:
        raise HTTPException(404)
    if t.other is not None:
        tell(request.app.state.nest, user.id, t.other, gone=message_id)
    if "application/json" in request.headers.get("accept", ""):
        return _json({"id": message_id})
    if pairs.talk(db, t.id, user.id) is None:  # it was the last of it, and nobody else has any
        return RedirectResponse(f"{_state(request)['base']}/", status_code=303)
    return RedirectResponse(f"{address}?around={before}#m-{before}" if before else address, status_code=303)


# --- one of the two is gone: what is left in the other's copy ---------------------------------------------


def _left(request: Request, db: Any, user: CurrentUser, conversation_id: int) -> pairs.Talk:
    t = pairs.talk(db, conversation_id, user.id) if 0 < conversation_id <= MOST else None
    if t is None:
        raise HTTPException(404)
    return t


@router.get("/{conversation_id:int}")
def left(
    request: Request, conversation_id: int, before: int = Query(0, ge=0, le=MOST), around: str = Query(""),
    user: CurrentUser = Depends(require_user), db: Database = bound(Database),
):  # fmt: skip
    t = _left(request, db, user, conversation_id)
    base = _state(request)["base"]
    if t.other is not None and t.other in users_by_ids(db, [t.other]):
        return RedirectResponse(f"{base}/with/{t.other}", status_code=303)
    if _state(request)["replies"] and _number(around) and not before:
        before = pairs.around_id(db, t, _number(around))
    values = _lines(db, t, user, before)
    values |= _quoted(request, db, t, user, values["lines"])
    return _page(request, "talk.html", other=0, name="", me=user, me_id=user.id, before=before, **values, blocked=False,
                 refused=_say(request)("This account was deleted. What you wrote to each other stays in your copy."), error="", typed="",
                 max_length=service.MAX_BODY, address=f"{base}/{t.id}")  # fmt: skip


@router.post("/{conversation_id:int}/delete")
async def left_delete(request: Request, conversation_id: int, user: CurrentUser = Depends(require_user), db: Database = bound(Database)):
    if (await request.form(max_files=0, max_fields=5)).get("sure") != "1":
        raise HTTPException(400)
    await run_in_threadpool(lambda: pairs.clear(db, _left(request, db, user, conversation_id), user.id))
    return RedirectResponse(f"{_state(request)['base']}/", status_code=303)


@router.post("/{conversation_id:int}/delete/{message_id:int}")
def left_drop(
    request: Request, conversation_id: int, message_id: int, user: CurrentUser = Depends(require_user), db: Database = bound(Database)
):
    t = _left(request, db, user, conversation_id)
    return _drop(request, db, t, user, message_id, f"{_state(request)['base']}/{t.id}")


# --- a message shown to the moderators -------------------------------------------------------------------


@router.get("/with/{other_id:int}/report/{message_id:int}")
def report(request: Request, other_id: int, message_id: int, user: CurrentUser = Depends(require_user), db: Database = bound(Database)):
    m, before, after, name = _reported(request, db, user, other_id, message_id)
    return _page(request, "show.html", m=m, before=before, after=after, name=name, me_id=user.id, other=other_id, done=False)


def _reported(request: Request, db: Any, user: CurrentUser, other_id: int, message_id: int) -> tuple[Any, list[Any], list[Any], str]:
    """A message of the other's in one's copy, and those around it."""
    t, name = _other(request, db, user, other_id)
    m, before, after = pairs.around(db, t, message_id) if t is not None and message_id <= MOST else (None, [], [])
    if m is None or m.sender_id != other_id:
        raise HTTPException(404)
    return m, before, after, name


@router.post("/with/{other_id:int}/report/{message_id:int}")
async def report_send(
    request: Request, other_id: int, message_id: int, user: CurrentUser = Depends(require_user), db: Database = bound(Database)
):
    form = await request.form(max_files=0, max_fields=20)
    more = {_number(x) for x in form.getlist("more")}

    def run() -> Response:
        m, _before, _after, name = _reported(request, db, user, other_id, message_id)
        pairs.show(db, pairs.between(db, user.id, other_id), user.id, m.id, more, str(form.get("reason", "")))
        return _page(request, "show.html", m=m, before=[], after=[], name=name, me_id=user.id, other=other_id, done=True)

    return await run_in_threadpool(run)


# --- the moderators' page: what was shown to them, and nothing else -----------------------------------------


def may(request: Request, user: CurrentUser) -> Callable[[int], bool] | None:
    """Where the site goes by rank (auth's judge_by_rank): whether this moderator judges what an account wrote, so that what
    is about them or somebody above waits for those above. Elsewhere None: all but their own."""
    return partial(may_judge, request, user) if by_rank(request.app.state.nest) else None


@admin.get("/")
def shown(request: Request, judged: int = 0, user: CurrentUser = Depends(moderator), db: Database = bound(Database)):
    return _shown(request, db, user, bool(judged))


def _shown(request: Request, db: Any, user: CurrentUser, judged: bool = False, *, status: int = 200, error: str = "") -> Response:
    rows = pairs.shown(db, user.id, judged=judged, may=may(request, user))
    names = _names(request.app.state.nest, db, {r.sender_id for r, _ in rows} | {r.reporter_id for r, _ in rows})
    return _page(request, "shown.html", status=status, rows=rows, names=names, judged=judged, error=error, days=_state(request)["reports_days"],
                 action=f"{request.app.state.nest.admin_root}/messages")  # fmt: skip


@admin.post("/{shown_id:int}")
async def judge(request: Request, shown_id: int, user: CurrentUser = Depends(moderator), db: Database = bound(Database)):
    """A shown message hidden from both, or kept. The audit log says so without a word of it."""
    form = await request.form()
    r = await run_in_threadpool(pairs.shown_one, db, shown_id) if shown_id <= MOST else None
    mine = may(request, user)
    if r is None or (r.sender_id == user.id if mine is None else not await run_in_threadpool(mine, r.sender_id)):
        raise HTTPException(404)
    hide = str(form.get("do")) == "hide"
    try:
        async with act(request, user, "messages.hide" if hide else "messages.keep", f"messages.message:{r.message_id}", account=r.sender_id,
                       judges=True, judged=str(form.get("judged") or ""), before="hidden" if r.hidden else "shown",
                       after="hidden" if hide else "shown"):  # fmt: skip
            await run_in_threadpool(pairs.judge, db, shown_id, hide=hide)
    except ActRefused as e:
        said = translator(request).scoped("auth")[0](e.message, **e.params)
        return await run_in_threadpool(partial(_shown, request, db, user, r.judged_at is not None, status=e.status_code, error=said))
    if hide != r.hidden and r.reporter_id:
        for one, other in ((r.sender_id, r.reporter_id), (r.reporter_id, r.sender_id)):
            tell(request.app.state.nest, one, other, again=True)
    return RedirectResponse(f"{request.app.state.nest.admin_root}/messages/", status_code=303)

