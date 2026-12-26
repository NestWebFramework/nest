"""The contact form, and the admin's messages."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import RedirectResponse, Response
from nest_auth import CurrentUser, act, current_user, known_as, not_theirs, require_somewhere
from nest_db import Database
from starlette.background import BackgroundTask
from starlette.concurrency import run_in_threadpool

from nest import admin_url, bound, render, translator
from nest.host import module_state
from nest_contact import forward, photos, service, subjects
from nest_contact.models import STATUSES
from nest_contact.service import ContactError

DAY = 86400  # seconds a form may stay open

router = APIRouter()
admin = APIRouter()  # the admin panel mounts it at <admin route>/contact
may_read = require_somewhere(subjects.MANAGE, subjects.PRIVATE)


def reader(request: Request, user: CurrentUser = Depends(may_read)) -> CurrentUser:
    """Who reads some of the messages: each page then shows those on their subjects."""
    if not _reach(request, user):
        raise not_theirs(request)
    return user


def _state(request: Request) -> dict[str, Any]:
    return module_state(request, "contact")


def _reach(request: Request, user: CurrentUser) -> subjects.Reach:
    return subjects.reach(_state(request)["settings"], user)


def _member(request: Request, db: Any) -> tuple[int, str] | None:
    """The signed-in member and the name others know them by, where the site offers to sign with it
    (never the email an account with no name would show)."""
    user = current_user(request) if _state(request)["settings"].get("member_name") else None
    if user is None:
        return None
    known = known_as(request.app.state.nest, db, [user.id]).get(user.id)
    return (user.id, known.name) if known is not None and known.name else None


def _privacy(request: Request, state: dict[str, Any]) -> str:
    """The privacy page set; else the template links the consent module's, when there is one."""
    return str(state["settings"].get("privacy_url") or "")


def _photos_on(state: dict[str, Any]) -> int:
    """How many photos a message may bring: none when the site keeps no files, or the
    media module (which cleans them) is not there."""
    n = int(state["settings"].get("photos") or 0)
    if n <= 0 or state.get("storage") is None:
        return 0
    try:
        from nest_media import clean_sent  # noqa: F401, PLC0415 - (an older one is not enough)
    except ImportError:
        return 0
    return min(n, 10)


def _said(t: Any, e: ContactError) -> str:
    return t(e.message).format(**e.params) if e.params else t(e.message)


def _form(request: Request, *, error: str = "", values: dict[str, str] | None = None, status_code: int = 200):
    state = _state(request)
    settings = state["settings"]
    nest = request.app.state.nest
    values = values or {}
    about = service.about_path(values.get("about") or request.query_params.get("despre"))
    member = _member(request, nest.bindings.get("nest.db"))
    if "topic" not in values:  # a link may say what it is about
        values = {**values, "topic": request.query_params.get("topic", "")}
    seen = str(values.get("stamp") or "")  # sent back too soon: the same page still, not one just shown
    age = service.stamp_age(nest.secret, seen) if seen else None
    return render(
        request,
        "contact/form.html",
        status_code=status_code,
        intro=str(settings.get("intro") or ""),
        topics=service.topics(settings.get("topics")),
        stamp=seen if age is not None and age <= DAY else service.stamp(nest.secret),
        about=about,
        values=values,
        error=error,
        sent=request.query_params.get("trimis") == "1",
        privacy=_privacy(request, state),
        action=state["base"] + "/",
        max_length=int(settings.get("max_length") or 5000),
        photos=_photos_on(state),
        photo_mb=int(settings.get("photo_max_mb") or 8),
        member=member[1] if member else "",
        keep_days=max(0, int(settings.get("keep_days") or 0)),
        mailed=any(forward.wanted(subjects.address_of(settings, k), nest.environ) for k, _ in service.topics(settings.get("topics"))),
    )


@router.get("/")
def form(request: Request):
    return _form(request)


@router.post("/")
async def send(request: Request, db: Database = bound(Database)):
    nest = request.app.state.nest
    state = _state(request)
    settings = state["settings"]
    t = translator(request)
    form = await request.form()
    values = {k: str(form.get(k, "")) for k in ("name", "email", "topic", "about", "body", "consent", "sign", "stamp")}
    done = RedirectResponse(state["base"] + "/?trimis=1", status_code=303)
    if str(form.get("website", "")):  # the honeypot: people cannot see it, robots fill it
        return done
    age = service.stamp_age(nest.secret, str(form.get("stamp", "")))
    if age is None or age < float(settings.get("min_seconds") or 0) or age > DAY:
        return _form(request, error=t("That was quick. Please send it again."), values=values, status_code=400)
    address = service.address_hash(nest.secret, request.client.host if request.client else "")
    member = await run_in_threadpool(_member, request, db) if values["sign"] == "1" else None
    allowed = _photos_on(state)
    sent = [f for f in form.getlist("photos") if getattr(f, "filename", "") and hasattr(f, "read")]
    prepared: list[tuple[bytes, str, int, int]] = []
    try:
        if sent and not allowed:
            raise ContactError("This form takes no photos.")
        if len(sent) > allowed:
            raise ContactError("At most {n} photos with a message.", n=allowed)
        if sent and photos.pending_count(db) >= int(settings.get("photos_waiting_max") or 300):
            raise ContactError("Too many photos are waiting to be seen; please try again in a few days.")
        max_bytes = int(settings.get("photo_max_mb") or 8) * 2**20
        max_length = int(settings.get("max_length") or 5000)
        max_links = int(settings.get("max_links") or 3)
        per_hour = int(settings.get("per_hour") or 3)
        if sent:  # what would refuse the message is looked at before its photos are read
            service.check(email=values["email"], body=values["body"], max_length=max_length, max_links=max_links)
            tries = int(settings.get("photo_tries") or 0)
            await run_in_threadpool(service.may_send_photos, db, address, per_hour, tries)
        for f in sent:
            data = await f.read(max_bytes + 1)
            prepared.append(await run_in_threadpool(photos.prepare, data, max_bytes))
        message_id, new = await run_in_threadpool(
            lambda: service.add(
                db,
                name=member[1] if member else values["name"],
                email=values["email"],
                topic=values["topic"],
                about=values["about"],
                body=values["body"],
                address=address,
                allowed_topics=[k for k, _ in service.topics(settings.get("topics"))],
                max_length=max_length,
                max_links=max_links,
                per_hour=per_hour,
                consent=bool(prepared) and str(form.get("consent", "")) == "1",
                user_id=member[0] if member else None,
            )
        )
    except ContactError as e:
        return _form(request, error=_said(t, e), values=values, status_code=400)
    if prepared:
        await run_in_threadpool(photos.store, db, state["storage"], message_id, prepared)
    await run_in_threadpool(service.forget_old, db, int(settings.get("keep_days") or 0), state.get("storage"))
    if new:  # mailed once: the same sent again is neither kept nor mailed twice
        done.background = _forwarding(request, db, message_id)
    return done


def _forwarding(request: Request, db: Any, message_id: int) -> BackgroundTask | None:
    """The message mailed to its subject's address, else to ``forward_to``, once the visitor has their
    answer (when one is set and mail is said in the environment); None when it is not mailed."""
    nest = request.app.state.nest
    settings = _state(request)["settings"]
    m = service.one(db, message_id)
    to = subjects.address_of(settings, m.topic) if m is not None else ""
    if m is None or not forward.wanted(to, nest.environ):
        return None
    label = dict(service.topics(settings.get("topics"))).get(m.topic, m.topic)
    link = ""
    if nest.admin_root is not None:
        link = f"{str(request.base_url).rstrip('/')}{admin_url(request, 'contact')}/{message_id}"
    t = nest.catalogs.translator(nest.catalogs.default)  # the site's language: its admins'
    return BackgroundTask(forward.send, nest.environ, to, m, t=t, site=nest.title, label=label, link=link,
                          signs=bool(settings.get("member_name")))


# --- the admin's messages ------------------------------------------------------------------


@admin.get("/")
def inbox(request: Request, status: str = "new", user: CurrentUser = Depends(reader), db: Database = bound(Database)):
    status = status if status in (*STATUSES, "photos") else "new"
    reach = _reach(request, user)
    counts = service.counts(db, reach)
    counts["photos"] = photos.pending_count(db, reach)
    return render(
        request,
        "contact/admin.html",
        messages=service.with_photos(db, reach=reach) if status == "photos" else service.listing(db, status, reach=reach),
        counts=counts,
        status=status,
        photos=int(_state(request)["settings"].get("photos") or 0) > 0 or counts["photos"] > 0,
        topics=dict(service.topics(_state(request)["settings"].get("topics"))),
        action=admin_url(request, "contact"),
    )


@admin.get("/{message_id:int}")
def message(request: Request, message_id: int, user: CurrentUser = Depends(reader), db: Database = bound(Database)):
    m = service.one(db, message_id, read=True, reach=_reach(request, user))
    if m is None:
        raise HTTPException(404)
    return _message_page(request, m, db)


def _message_page(request: Request, m: Any, db: Any, *, error: str = "", status_code: int = 200):
    state = _state(request)
    settings = state["settings"]
    choices = state["lookup"]("gallery.choices") if state["galleries"]() else None
    return render(
        request,
        "contact/message.html",
        status_code=status_code,
        m=m,
        photos=photos.of_message(db, m.id),
        galleries=choices or [],
        can_publish=bool(state["galleries"]()),
        page_title=service.title_of(m.about),
        album=str(settings.get("album") or ""),
        error=error,
        topics=dict(service.topics(settings.get("topics"))),
        action=admin_url(request, "contact"),
    )


# A photo awaiting approval, to the admins only: never cached, never sniffed, nothing in it
# run (a picture is all it can be: it was read whole and written again when it came).
PRIVATE_HEADERS = {
    "Cache-Control": "private, no-store",
    "X-Content-Type-Options": "nosniff",
    "Content-Security-Policy": "default-src 'none'; sandbox",
    "Content-Disposition": "inline",
    "Cross-Origin-Resource-Policy": "same-origin",
}


@admin.get("/{message_id:int}/photos/{photo_id:int}")
def photo(
    request: Request,
    message_id: int,
    photo_id: int,
    user: CurrentUser = Depends(reader),
    db: Database = bound(Database),
):
    p = photos.one(db, message_id, photo_id)
    storage = _state(request).get("storage")
    if service.one(db, message_id, reach=_reach(request, user)) is None:
        raise HTTPException(404)
    if p is None or not p.key or storage is None or p.kind not in photos.TYPES:
        raise HTTPException(404)
    try:
        with storage.open(p.key) as f:
            data = f.read()
    except (OSError, ValueError):
        raise HTTPException(404) from None
    return Response(data, media_type=p.kind, headers=PRIVATE_HEADERS)


@admin.post("/{message_id:int}/photos/{photo_id:int}")
async def decide(
    request: Request,
    message_id: int,
    photo_id: int,
    user: CurrentUser = Depends(reader),
    db: Database = bound(Database),
):
    state = _state(request)
    settings = state["settings"]
    form = await request.form()
    back = RedirectResponse(f"{admin_url(request, 'contact')}/{message_id}", status_code=303)
    p = await run_in_threadpool(photos.one, db, message_id, photo_id)
    m = await run_in_threadpool(lambda: service.one(db, message_id, reach=_reach(request, user)))
    if m is None or p is None:
        raise HTTPException(404)
    scope = subjects.scope_of(settings, m.topic)
    if str(form.get("do", "")) == "reject":
        async with act(request, user, "contact.photo_reject", f"contact.photo:{p.id}", before=f"#{m.id}", scope=scope):
            await run_in_threadpool(photos.reject, db, state.get("storage"), message_id, photo_id)
        return back
    where = str(form.get("gallery", ""))

    def publish() -> Any:
        return photos.publish(
            db,
            state.get("storage"),
            state["lookup"],
            message_id,
            photo_id,
            caption=service.clean(str(form.get("caption", "")))[:2000],
            alt=service.clean(str(form.get("alt", ""))).replace("\n", " ")[:300],
            credit=service.clean(str(form.get("credit", ""))).replace("\n", " ")[:200],
            gallery=int(where) if where.isdigit() else None,
            page=m.about if where == "page" else "",
            title=" ".join(str(form.get("title", "")).split())[:300] or service.title_of(m.about),
            album=str(settings.get("album") or ""),
            album_title=str(settings.get("album_title") or ""),
            user_id=getattr(user, "id", None),
        )

    try:
        async with act(request, user, "contact.photo_publish", f"contact.photo:{p.id}", ask_why=False, before=f"#{m.id}", scope=scope):
            await run_in_threadpool(publish)
    except ContactError as e:
        return _message_page(request, m, db, error=_said(translator(request), e), status_code=400)
    return back


@admin.post("/{message_id:int}/status")
async def change(request: Request, message_id: int, user: CurrentUser = Depends(reader), db: Database = bound(Database)):
    """A message's state, or the message deleted. The log keeps nothing of what a visitor wrote, nor who
    they were: they have no account whose going would take it away."""
    form = await request.form()
    status = str(form.get("status", ""))
    m = await run_in_threadpool(lambda: service.one(db, message_id, reach=_reach(request, user)))
    if m is None:
        raise HTTPException(404)
    scope = subjects.scope_of(_state(request)["settings"], m.topic)
    if status == "delete":
        async with act(request, user, "contact.delete", f"contact.message:{m.id}", level="danger", before=m.status, scope=scope):
            await run_in_threadpool(service.remove, db, message_id, _state(request).get("storage"))
    elif status in STATUSES:
        async with act(request, user, "contact.status", f"contact.message:{m.id}", ask_why=False, before=m.status, after=status, scope=scope):
            await run_in_threadpool(service.set_status, db, message_id, status)
    return RedirectResponse(admin_url(request, "contact") + "/", status_code=303)
