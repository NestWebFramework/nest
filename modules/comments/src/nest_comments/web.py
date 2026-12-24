"""Comment threads in any page, posting, and moderation."""

from __future__ import annotations

from typing import Any
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import RedirectResponse, Response
from markupsafe import Markup
from nest_auth import CurrentUser, act, current_user, require
from nest_db import Database
from starlette.concurrency import run_in_threadpool

from nest import admin_url, bound, is_htmx, local_path, render, translator
from nest.host import module_state
from nest_comments import service
from nest_comments.service import CommentError

router = APIRouter()
admin = APIRouter()  # moderation: the admin panel mounts it at <admin route>/comments
moderator = require("comments.moderate")


def _state(request: Request) -> dict[str, Any]:
    return module_state(request, "comments")


def thread_html(
    request: Request, subject: str, *, notice: str = "", error: str = "", values: dict | None = None
) -> Markup:
    """A subject's thread and its form, as any page embeds it with {{ comments(subject) }}."""
    nest = request.app.state.nest
    state = _state(request)
    db = nest.bindings.get("nest.db")
    roots, total = service.thread(db, subject)
    user = current_user(request)
    context = {
        **nest.template_context(request),
        "subject": subject,
        "sig": service.sign(nest.secret, subject),
        "stamp": service.stamp(nest.secret),
        "roots": roots,
        "total": total,
        "user": user,
        "action": state["action"],
        "can_post": user is not None or state["allow_guests"],
        "login": state["login"],
        "notice": notice,
        "error": error,
        "values": values or {},
        "max_depth": state["max_depth"],
    }
    return Markup(nest.templates.get_template("comments/thread.html").render(context))


def _status_for(state: dict[str, Any], user: CurrentUser | None) -> str:
    mode = state["moderation"]
    if user is not None and user.can("comments.moderate"):
        return "approved"
    if mode == "all" or (mode == "guests" and user is None):
        return "pending"
    return "approved"


def _kept_from_writing(nest: Any, t: Any, user_id: int, subject: str) -> str:
    """Why this member may not write now, as the application says it: any module may answer
    "comments.may_write" ({"user_id", "subject"}) with False, a message, or (a message, its
    params); None, it has nothing against it. How a mute given elsewhere holds here too."""
    for answer in nest.gather("comments.may_write", {"user_id": user_id, "subject": subject}):
        if answer is False:
            return t("You may not write here for now.")
        if isinstance(answer, str) and answer:
            return t(answer)
        if isinstance(answer, tuple) and len(answer) == 2:
            return t(answer[0], **answer[1])
    return ""


@router.post("/post")
async def post(request: Request, db: Database = bound(Database)):
    nest = request.app.state.nest
    state = _state(request)
    t = translator(request)
    form = await request.form()
    subject = str(form.get("subject", ""))
    referer = urlsplit(request.headers.get("referer", ""))
    same_site = referer.netloc in ("", request.headers.get("host", ""))
    back = (
        local_path(referer.path + (f"?{referer.query}" if referer.query else ""))
        if same_site
        else "/"
    )
    if not service.SUBJECT.match(subject) or str(form.get("sig", "")) != service.sign(
        nest.secret, subject
    ):
        raise HTTPException(400, "comments are not open here")
    user = current_user(request)
    values = {k: str(form.get(k, "")) for k in ("author_name", "author_email", "body", "parent_id")}

    def again(error: str = "", notice: str = "", keep: bool = True) -> Response:
        if not is_htmx(request):
            return RedirectResponse(back, status_code=303)
        html = thread_html(
            request, subject, error=error, notice=notice, values=values if keep else None
        )
        return Response(str(html), media_type="text/html")

    if user is None and not state["allow_guests"]:
        return again(t("Sign in to comment."))
    if str(form.get("website", "")):  # the honeypot: people cannot see it, robots fill it
        return again(notice=t("Thank you. Your comment awaits approval."), keep=False)
    age = service.stamp_age(nest.secret, str(form.get("stamp", "")))
    if age is None or age < state["min_seconds"] or age > 86400:
        return again(t("That was quick. Please send it again."))
    address = service.address_hash(nest.secret, request.client.host if request.client else "")

    most: int | None = None  # so many an hour (none: no limit)
    if user is None:
        most = int(state["per_hour"])
    elif not user.can("comments.moderate"):
        # members are accountable for what they write: a limit only where the site sets one
        most = int(state["members_per_hour"] or 0)
        most = most if most > 0 else None
        if why := await run_in_threadpool(_kept_from_writing, nest, t, user.id, subject):
            return again(why)
    twice = await run_in_threadpool(
        lambda: service.repeated(
            db, subject, values["body"], user_id=user.id if user else None, address=address
        )
    )
    if twice is not None:  # sent already (a double click, a resent form): not kept twice
        return again(notice=t("We already have this comment. Thank you."), keep=False)
    parent = values["parent_id"]
    status = _status_for(state, user)
    try:
        await run_in_threadpool(
            service.add,
            db,
            subject,
            values["body"],
            author_name=(user.label if user else values["author_name"]),
            author_email=(user.email if user else values["author_email"]),
            user_id=user.id if user else None,
            parent_id=int(parent) if parent.isdigit() else None,
            status=status,
            address=address,
            max_depth=state["max_depth"],
            per_hour=most,
        )
    except CommentError as e:
        return again(t(e.message, **e.params))
    notice = (
        t("Thank you. Your comment awaits approval.")
        if status == "pending"
        else t("Your comment is published.")
    )
    return again(notice=notice, keep=False)


@admin.get("/")
def moderate(
    request: Request,
    status: str = "pending",
    user: CurrentUser = Depends(moderator),
    db: Database = bound(Database),
):
    status = status if status in ("pending", "spam", "approved") else "pending"
    return render(
        request,
        "comments/moderate.html",
        comments=service.queue(db, status),
        status=status,
        action=admin_url(request, "comments"),
    )


@admin.post("/{comment_id:int}/status")
async def change(
    request: Request,
    comment_id: int,
    user: CurrentUser = Depends(moderator),
    db: Database = bound(Database),
):
    """A comment published, marked as an advert or deleted: the last two with a reason, its text kept."""
    form = await request.form()
    was, status = await run_in_threadpool(service.comment, db, comment_id), str(form.get("status", ""))
    if was is None:
        raise HTTPException(404)
    judged = str(form.get("judged") or "") or ("advert" if status == "spam" else "")
    down = status in ("spam", "deleted")
    try:
        async with act(request, user, f"comments.{status if status in service.STATUSES else 'change'}",
                       f"comments.comment:{was.id}", account=was.user_id, judges=True, judged=judged if down else "",
                       ask_why=None if down else False, before=was.status, after=status,
                       words=(was.body, "") if down else None):
            c = await run_in_threadpool(service.set_status, db, comment_id, status)
    except CommentError as e:
        raise HTTPException(400, e.message) from None
    if c is None:
        raise HTTPException(404)
    if is_htmx(request):
        return render(
            request,
            "comments/moderate.html",
            fragment="row",
            c=c,
            action=admin_url(request, "comments"),
            status=c.status,
        )
    return RedirectResponse(admin_url(request, "comments") + "/", status_code=303)
