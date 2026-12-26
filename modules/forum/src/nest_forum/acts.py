"""What the forum's moderators and the keepers of its boards do, in the site's audit log: their acts in
words, what a topic, a post and a board are called there, the text kept of what was hidden or taken away;
and the reason asked for on a page of the forum's own, where the site wants one and the form had none."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any
from urllib.parse import urlsplit

from fastapi import HTTPException, Request
from fastapi.responses import Response
from fastapi.routing import APIRoute
from nest_auth import JUDGED, ActRefused, act, by_field, current_user, in_words
from sqlalchemy import select

from nest import admin_url, is_htmx, local_path, render, translator
from nest.host import module_state
from nest_forum import finding
from nest_forum.models import Board, Post, Topic

FIELDS = {
    "title": "Name of the board",
    "description": "Description",
    "position": "Order",
    "staff_topics": "Only its moderators start topics (members reply)",
    "statuses": "Its topics' statuses, separated by commas",
    "group_key": "Group",
    "notice": "A line above the form for a new topic",
    "support": "Its topics gather supporters",
}


def _into(s: Any, before: str, after: str) -> tuple[str, str]:
    return s._("{n} posts", n=before) if before else "", s._("Topic {n}", n=after) if after else ""


def _gone(s: Any, before: str, after: str) -> tuple[str, str]:
    """"boards/topics/posts/title": what went with it (a topic: "//posts/", its title is its author's words)."""
    *counts, title = before.split("/", 3)
    words = ("{n} boards", "{n} topics", "{n} posts")
    said = ", ".join(s._(w, n=n) for w, n in zip(words, counts, strict=True) if n)
    return f"{title}: {said}" if title else said, after


ACTS: dict[str, Any] = {
    "forum.topic_pin": "Topic pinned",
    "forum.topic_unpin": "Topic no longer pinned",
    "forum.topic_lock": "Topic closed",
    "forum.topic_unlock": "Topic open again",
    "forum.topic_hide": "Topic hidden",
    "forum.topic_show": "Topic shown again",
    "forum.topic_archive": "Topic put in the archive",
    "forum.topic_unarchive": "Topic taken out of the archive",
    "forum.topic_status": "Topic given a status",
    "forum.topic_move": "Topic moved to another board",
    "forum.topic_merge": ("Topic merged into another", _into),
    "forum.topic_delete": ("Topic deleted", _gone),
    "forum.post_hide": ("Forum post hidden", in_words()),
    "forum.post_show": ("Forum post shown again", in_words()),
    "forum.post_keep": "Reported forum post kept",
    "forum.post_edit": "Another's forum post edited",
    "forum.poll_close": "Poll closed",
    "forum.poll_open": "Poll open again",
    "forum.poll_edit": "Poll edited",
    "forum.member_mute": ("Kept from writing on the forum", lambda s, before, after: (before, s._("{n} h", n=after) if after else "")),
    "forum.member_unmute": "Let write on the forum again",
    "forum.board_add": "Board added",
    "forum.board_save": ("Board changed", by_field(FIELDS)),
    "forum.board_archive": "Board put in the archive",
    "forum.board_unarchive": "Board taken out of the archive",
    "forum.board_delete": ("Board deleted", _gone),
    "forum.moderator_add": "Made a board's moderator",
    "forum.moderator_remove": "No longer a board's moderator",
}
KINDS = {"forum.topic": "Topic {n}", "forum.post": "Forum post {n}", "forum.board": "Board {n}"}


def names(asked: tuple[Request, set[tuple[str, str]]]) -> dict[tuple[str, str], dict[str, Any]]:
    """audit.names: topics and boards by their titles, posts by number, each opening for a moderator."""
    request, wanted = asked
    _ = translator(request).scoped("forum")[0]
    numbers: dict[str, set[int]] = {k: set() for k in KINDS}
    for target, _scope in wanted:
        kind, _sep, n = target.partition(":")
        if kind in KINDS and n.isdecimal() and len(n) < 10:
            numbers[kind].add(int(n))
    if not any(numbers.values()):
        return {}
    user, base = current_user(request), module_state(request, "forum")["base"]
    with request.app.state.nest.bindings.get("nest.db").session() as s:
        topics = {t.id: t for t in s.scalars(select(Topic).where(Topic.id.in_(numbers["forum.topic"])))}
        boards = {b.id: b for b in s.scalars(select(Board).where(Board.id.in_(numbers["forum.board"])))}
        posts = set(s.scalars(select(Post.id).where(Post.id.in_(numbers["forum.post"]))))
    reads, keeps = (user is not None and user.can(right) for right in ("forum.moderate", "forum.boards"))
    out: dict[tuple[str, str], dict[str, Any]] = {}
    for target, scope in wanted:
        kind, _sep, number = target.partition(":")
        if kind not in KINDS or not number.isdecimal() or len(number) >= 10:
            continue
        n, called, href = int(number), "", None
        if kind == "forum.topic" and n in topics:
            called, href = topics[n].title, f"{base}/t/{n}" if reads else None
        elif kind == "forum.board" and n in boards:
            called, href = boards[n].title, f"{admin_url(request, 'forum')}/boards/{boards[n].slug}" if keeps else None
        elif kind == "forum.post" and n in posts:
            href = f"{base}/p/{n}" if reads else None
        out[target, scope] = {"name": called or _(KINDS[kind], n=n), "href": href}
    return out


def opening(db: Any, t: Topic) -> str:
    """A topic's title and the words it was opened with: its author's, kept when it is hidden or deleted."""
    with db.session() as s:
        first = s.scalar(select(Post).where(Post.topic_id == t.id, Post.author_id == t.author_id).order_by(Post.id).limit(1))
    return f"{t.title}\n\n{finding.plain(first.body)}" if first is not None else t.title


# acts that say a member did nothing wrong: not for one to do on their own writing (hiding it is)
JUDGES = {"forum.post_keep", "forum.post_show", "forum.topic_show"}
# and those that take a member's words away or change them: not for one to do to somebody above them, where the
# site goes by rank (auth's judge_by_rank); hiding one's own there is somebody else's too
TAKES = {"forum.post_hide", "forum.topic_hide", "forum.post_edit", "forum.topic_merge", "forum.topic_delete", "forum.poll_edit"}


def on_writing(request: Request, user: Any, code: str, target: str, author: int, form: Any, *, asks: bool = True, **more: Any) -> Any:
    """An act on what a member wrote, by a moderator: with a reason (one of the short list, or their own
    words) where the site asks reasons, except on the moderator's own writing."""
    judged = str(form.get("judged") or "")
    ranked = module_state(request, "auth")["judge_by_rank"] and code in TAKES and (author != user.id or code.endswith("_hide"))
    return act(request, user, code, target, account=author, judged=judged, judges=bool(code in JUDGES or ranked),
               ask_why=None if asks and author != user.id else False, **more)


class Asking(APIRoute):
    """The forum's pages stand outside the admin panel, which asks for a missing reason by itself: here an act
    refused for want of one is asked for on forum/why.html, the form's values sent again with it."""

    def get_route_handler(self) -> Callable[[Request], Any]:
        handler = super().get_route_handler()

        async def asking(request: Request) -> Response:
            try:
                return await handler(request)
            except ActRefused as e:
                if e.status_code == 400 and not is_htmx(request):
                    return _ask(request, e)
                raise HTTPException(e.status_code, translator(request)(e.message, **e.params)) from None

        return asking


def _ask(request: Request, e: ActRefused) -> Response:
    form, t = getattr(request, "_form", None) or {}, translator(request)
    url, base = urlsplit(request.headers.get("referer") or ""), module_state(request, "forum")["base"]
    came = f"{url.path}{'?' + url.query if url.query else ''}" if url.netloc == request.headers.get("host", "") else ""
    pairs = form.multi_items() if hasattr(form, "multi_items") else []
    return render(
        request, "forum/why.html", status_code=e.status_code, action=request.url.path, base=base,
        said=t(e.message, **e.params) if "why" in form or form.get("reason") else "",
        typed=str(form.get("why") or form.get("reason") or "")[:500], judged=JUDGED, chosen=str(form.get("judged") or ""),
        values=[(k, v) for k, v in pairs if isinstance(v, str) and k not in ("why", "reason", "judged", "csrf_token", "came")],
        back=local_path(str(form.get("came") or "") or came, f"{base}/"),
    )  # fmt: skip
