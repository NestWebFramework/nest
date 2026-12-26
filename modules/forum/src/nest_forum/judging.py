"""A moderator's decisions on a member's post or on the member, each in the audit log and within the site's rules
(nest_auth.judging): for the forum's own pages, and for an application with one page for all its reports. The
caller has asked whether ``user`` looks after the board; none of these runs on the event loop."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from fastapi import HTTPException
from nest_auth import CurrentUser, act, check_anothers, check_stop, may_act_on, stop_choices
from sqlalchemy import select

from nest import translator
from nest.host import module_state
from nest_forum import finding, moderation, service
from nest_forum.acts import on_writing
from nest_forum.models import Post


def judge_post(
    request: Any, db: Any, p: Post, user: CurrentUser, hide: bool | None, form: Mapping[str, Any], *, scope: str = ""
) -> Post | None:
    """A post hidden (True), shown again (False), or, when it was reported, kept as it is (None); its reports are
    seen to. ``form``: the reason (``why``, ``judged``), as the request brought it."""
    if hide is None:
        with on_writing(request, user, "forum.post_keep", f"forum.post:{p.id}", p.author_id, form, scope=scope):
            moderation.resolve(db, p.id)
        return p
    with on_writing(request, user, "forum.post_hide" if hide else "forum.post_show", f"forum.post:{p.id}", p.author_id, form,
                    before="hidden" if p.hidden else "shown", after="hidden" if hide else "shown",
                    words=(finding.plain(p.body), "") if hide else None, scope=scope):
        now = service.hide_post(db, p.id, hide)
        if now is None:
            raise HTTPException(404)
    finding.index_posts(finding.search_index(request), db, module_state(request, "forum")["base"], [p.id])
    moderation.resolve(db, p.id)
    return now


def _may_act_on(request: Any, db: Any, who: int, by: CurrentUser, scope: str) -> None:
    """403, said plainly, when the account holds a role, everywhere or in a scope, the moderator does
    not (an administrator's, say): none mutes it, nor lifts its mute. An account gone has none."""
    if not may_act_on(request.app.state.nest, db, by, who, scope):
        raise HTTPException(
            403, translator(request).scoped("forum")[0](
                "This account holds a role you do not have: only an administrator may act on it.")
        )  # fmt: skip


def stop_member(
    request: Any, db: Any, user: CurrentUser, user_id: int, hours: int, reason: str, *, scope: str = "", written: Any = None,
    judged: str = "",
) -> Any:
    """A member kept from writing on the forum for one of the choices (``scope``: in that part of the site;
    ``written``: when what it is for was); until when."""
    _ = translator(request).scoped("forum")[0]
    if user_id == user.id:
        raise HTTPException(400, _("Not oneself."))
    _may_act_on(request, db, user_id, user, scope)
    if hours not in moderation.hour_choices(module_state(request, "forum").get("mute_hours", "")):
        raise HTTPException(400, _("Choose how long."))
    nest = request.app.state.nest
    with act(request, user, "forum.member_mute", f"account:{user_id}", judges=True, reason=reason, judged=judged, after=hours,
             scope=scope) as a:
        check_anothers(nest, db, user, moderation.muted_by(db, user_id, scope), scope)
        check_stop(nest, db, user, user_id, hours, scope, written=written, act_id=a.id)
        return moderation.mute(db, user_id, hours, user.id, reason, scope)


def lift_stop(request: Any, db: Any, user: CurrentUser, user_id: int, *, scope: str = "", judged: str = "") -> None:
    """A member may write on the forum again (``scope``: in that part of the site)."""
    _may_act_on(request, db, user_id, user, scope)
    with act(request, user, "forum.member_unmute", f"account:{user_id}", judges=True, judged=judged, scope=scope):
        check_anothers(request.app.state.nest, db, user, moderation.muted_by(db, user_id, scope), scope)
        moderation.unmute(db, user_id, scope)


def choices(request: Any, user: Any, scope: str = "") -> list[int]:
    """The hours this moderator may stop somebody for, of those offered."""
    return stop_choices(request, user, moderation.hour_choices(module_state(request, "forum").get("mute_hours", "")), scope)


def around(db: Any, p: Post, each: int = 1) -> tuple[list[Post], list[Post]]:
    """The posts before and after one in its topic, for whoever judges it (the hidden too)."""
    with db.session() as s:
        here = select(Post).where(Post.topic_id == p.topic_id)
        before = s.scalars(here.where(Post.id < p.id).order_by(Post.id.desc()).limit(each)).all()
        after = s.scalars(here.where(Post.id > p.id).order_by(Post.id).limit(each)).all()
        s.expunge_all()
        return list(reversed(before)), list(after)
