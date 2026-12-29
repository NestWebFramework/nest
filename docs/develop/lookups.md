---
title: "Lookups: modules that cooperate without importing each other"
description: "host.answer, host.lookup, host.gather and nest.answered; fallbacks and their priorities; shortcodes; background tasks; the lookups Nest's modules answer."
---

# Lookups: modules that cooperate without importing each other

Modules are reused across applications in any combination: a site may have content
and the gallery, another the gallery alone, a third content and comments. If content
imported the gallery, it could not run without it, and an upgrade of one could break
the other. So modules talk through the application instead: one **answers** a named
question, another **asks** it, and neither imports the other.

`nest validate --strict` enforces the rule: importing a package one does not depend on,
or reading another module's state, is reported.

## The four calls

| Call | What it does |
|---|---|
| `host.answer(name, fn)` | registers `fn(key)` as an answer to `name` |
| `host.lookup(name, key=None)` | asks every module that answers `name`, in start order; the first answer that is not `None` wins |
| `host.gather(name, key=None)` | every module's answer that is not `None`, as a list; an answer that raises is logged and skipped (`nest.gather(..., strict=True)`: raised) |
| `nest.answered(name)` | whether any module answers `name`, on the application object (`request.app.state.nest`); `nest.answering(name)`: which |

The same `lookup`, `gather` and `answered` are on `request.app.state.nest`, for handlers.
A name is a dotted string by convention: the module that defines the question first
(`seo.urls`, `forum.board`, `admin.waiting`). The key and the answer are plain data:
dicts, lists, strings. A module that answers a question returns `None` for what it does
not know, so the next one may answer.

## One answer: lookup

A module that wants a members-only board for one of its records (a club, a team) takes it
from whichever module answers `forum.board`. The forum answers it, making the board the
first time it is asked:

```python
def setup(host: ModuleHost) -> None:
    def board_for(key: Any) -> dict[str, str] | None:
        """forum.board: a board with this scope, made if missing, and its address."""
        from nest_forum import service

        if not isinstance(key, dict) or not key.get("scope") or not key.get("title"):
            return None
        b = service.ensure_board(
            host.bound("nest.db"),
            str(key["title"]),
            slug=str(key.get("slug") or key["title"]),
            description=str(key.get("description") or ""),
            scope=str(key["scope"]),
        )
        return {"slug": b.slug, "url": f"{host.state['base']}/{b.slug}/"}

    host.answer("forum.board", board_for)
```

and the other module (here a hypothetical `example`) asks:

```python
board = host.lookup("forum.board", {"scope": "example/team:7", "title": "The team"})
```

Without a module answering, the lookup returns `None` and the page simply has no board.
A module that would rather use another's service when it is there, and its own way
otherwise, asks `nest.answered` first. The content module frames an article's pictures
the way the gallery shows its photos, only when the gallery is in the application:

```python
nest = request.app.state.nest
if nest.answered("gallery.spotlight"):
    shown = nest.lookup(
        "gallery.spotlight",
        {
            "html": body,
            "all": bool(state["settings"].get("pictures_open_large")),
            "viewer": nest.asset("gallery", "lightbox.js"),
        },
    )
    if shown:
        body = shown["html"]
```

## Every answer: gather

`gather` collects from all. The seo module builds the sitemap from every module's
`seo.urls`; the geo module's near-me page shows what every module has near a point:

```python
def groups(request: Request, lat: float, lon: float) -> list[dict[str, Any]]:
    state = module_state(request, "geo")
    q = {"lat": lat, "lon": lon, "km": state["radius_km"], "limit": state["limit"]}
    return [
        answer
        for answer in state["gather"]("geo.near", q)
        if isinstance(answer, dict) and answer.get("places")
    ]
```

A module with places takes part by answering:

```python
host.answer("geo.near", lambda q: {"title": "On the map", "places": [
    {"title": ..., "url": ..., "km": ..., "note": ...}, ...]})
```

`gather` is also how a module tells the others something happened: the translations
module gathers `translations.changed` after a save, and the content module answers it by
refreshing its addresses and search index. Nobody has to know who listens.

## Who may read a place

The hub's rooms and the forum's public boards each have their own simple rules (`read: members`, `public_read`). An application
with parts for some of its members only answers one question, and the answer is the whole rule, asked on every road to the place:

```python
def access(ask):
    user, place = ask["user"], ask["place"]     # None: a visitor; "hub:lounge", "forum:chess-problems"
    level = LEVELS.get(place, "team")           # not in the table: the team's alone
    plays = ask["memo"].setdefault("plays", clubs_of(user))  # read once a request
    ...
    return {"read": True, "write": True, "judge": False, "scope": "club:chess",
            "kind": "club", "label": {"en": "Chess players"}, "open": False}

host.answer("place.access", access)
host.answer("place.wider", lambda q: rank(q["to"]) < rank(q["from"]))
```

`judge`: hides, mutes and sees the reports there; `scope`: the part of the site where that judge's mutes hold, and whose mutes hold
this member ("": everywhere); `held`: until when this member may not write there; `label`, `note`, `notice`: said to the reader (by its
name, at the writing box, under its name); `open`: anyone reads it. No answer, or one that fails, is a closed place. `nest_auth.place_access` asks it,
for a module with places of its own. Tell the modules when it changed for a member: `gather("place.changed", user_id)`.

## An account deleted, and the copy of its data

A module with a column that holds an account's number answers three questions about it, all of them or none:

- `account.forget` (the number): the account is about to be deleted. Delete what is the member's alone (choices, votes, follows, what they had read), and
  take the number off what is others' too (a mute they gave, a page they edited). What they wrote for everyone may stay as written: an application
  that promises more deletes it first (`nest_forum.erase`, `nest_hub.erase`, then `nest_proposals.erase`, `nest_contact.erase`). It may be asked
  again after a failure, so it does no harm twice.
- `account.export` (the number) → a dict, or None: all of theirs, for the copy they download (keys) or an administrator makes for them
  (`nest_auth.export.copy_of`). Of what others wrote about them, at most that they did, never the words or who.
- `account.join`: below.

`tests/test_account_rows.py` lists what becomes of every such column of Nest's modules, looks at every table, and fails for a column that is not in its lists.

## Two accounts made one

A person with two accounts may make them one (`nest_auth.join_accounts`; the vouch module has the pages). A module with rows of an
account's moves its own:

```python
def join(ask):
    s, old, new = ask["s"], ask["old"], ask["new"]    # the transaction's session; two account numbers
    move_rows(s, Letter.author_id, old, new)
    move_rows(s, Vote.user_id, old, new, Vote.poll_id)                       # one a poll: the kept account's stays
    move_rows(s, Support.user_id, old, new, (Support.kind, Support.item))    # one for each pair of these
    move_rows(s, Mute.user_id, old, new, ONE, later=Mute.until)              # one an account: the later end stays
    return lambda: tell_open_pages(new)               # or None: done once all of it is kept

host.answer("account.join", join)
```

- Work in `ask["s"]` alone: no session of your own, no commit, no file, nothing sent. All the modules' work is kept together or not at
  all, and may be asked again after a failure.
- What keeps an account from something (a mute, a block by it or of it) stays in force whichever of the two had it. A row that would now
  be about oneself (thanks to one's own post) goes.
- `ask["name"]`: what the account that stays is called, for names kept beside what was written.
- Raise `JoinRefused` where the two may not be made one. A module that answers `account.forget` answers this too, or no accounts are joined.

## The lookups in Nest's modules

| Name | Answered by | Asked by | Key → answer |
|---|---|---|---|
| `seo.urls` | content, gallery, maps, docs | seo (gather) | none → a list of `{path, title, kind, group, subject, lastmod, images, edit}` |
| `seo.text` | content | seo (lookup) | a subject (`"content.entry:12"`) → `{lead, text, context}`, the page's words for SEO proposals |
| `seo.site_url` | seo | the host (prefixed language URLs) | none → the site's public address |
| `forum.board` | forum | any module with members' boards | `{scope, title, slug?, description?}` → `{slug, url}` |
| `forum.home` | a module that owns a board (`nest_forum.talk`) | forum | `{owner, board, topic}` (`topic` None: the board itself) → the path of that module's page |
| `forum.kept` | the application | forum | a board's slug → whether its pages count on that board: the panel then neither archives nor deletes it |
| `proposals.take` | proposals | a module that reads ideas sent from another site | `{key, place, title, text, day, step, since, version, reason, same_as, answers}` → the proposal's number, or None; the same `key` again brings it up to date |
| `proposals.withdraw` | proposals | the same | `{prefix, keep, keep_under}` → how many of that prefix, not in `keep` nor of a prefix in `keep_under`, are hidden and their words deleted |
| `proposals.news` | the application | proposals | `{request, shelf, version}` → the path where that release is told of (else the shelf's `news`) |
| `remote_gallery.photos` | remote-gallery | any module showing photos of a place | `{place, gallery, n, look, order, from, lang}` → `{photos: [{small, large, alt, caption, credit, gallery, url}], galleries, site, look}`, none when there are none. In a template: `photos_from(place=...)` |
| `places.find` | recipes | gallery | `{q}` (a name) or `{refs}` → places `[{ref, name, detail, url}]`; none when no places service is set |
| `gallery.spotlight` | gallery | content | `{html, all, viewer}` → `{html, used}`, an article's pictures framed |
| `geo.near` | maps | geo (gather) | `{lat, lon, km, limit}` → `{title, places: [...]}` |
| `maps.element` | maps | any module showing a map on its pages | `{request, data, lat, lng, zoom, title, fit}` → a map's HTML |
| `map.points` | content | maps (gather) | `{locale}` → places to show on a map |
| `comments.may_write` | an application | comments (gather) | `{"user_id", "subject"}` → `False`, a message or `(message, params)` when this member may not write now; none otherwise |
| `account.forget` | every module with an account's rows | whoever deletes an account (gather) | an account's number: its rows go, or are nobody's |
| `account.join` | the same | `nest_auth.join_accounts` (gather) | `{s, old, new, name}` → a function to call once all is kept, or None |
| `account.export` | the same | keys, and an administrator's copy (`gather_named`) | an account's number → a dict, or None |
| `people.icons` | avatars | `nest_auth.icons_of(request, ids)`, `icons_beside(nest, ids)` (lookup) | account numbers → `{number: {box, colour, path}}`: an svg's viewBox, its ground (`#rrggbb`) and what a pen one unit wide draws on it in white. `auth/icon.html` draws it |
| `avatars.stays` | an application | avatars (gather) | an account's number → `True` when this member may not take another icon now (kept from writing, say) |
| `chat.said` | any module that shows the chat's rooms on pages of its own (hub) | chat (gather) | a message as `service.say` gives it: it was just written. Talks between two are told as well: answer for your rooms only |
| `chat.judged` | the same | chat (gather) | `{id, room, hidden}`: a moderator hid a message, or kept it |
| `chat.blocked` | the same | chat (gather) | `{user_id, speaker, on}`: a member blocked a speaker, or took it back |
| `chat.changed` | the same | chat, and an application's own route after it corrected or signed (gather) | `{room, ids, what}`, `what`: `edit` or `signs`: these messages are to be shown anew |
| `chat.gone` | the same | the same (gather) | `{room, ids}`: these messages were deleted, by their writer or with an account |
| `bell.rows` | hub, forum, meetings: any module that tells a member something | an application that draws a bell (gather) | `{user, language, limit, memo}` → rows, the newest first: `{at, kind, parts, href, new, where, by, quiet}` ([their shapes](/docs/reference/modules/meetings)). What this member may not read now is not among them |
| `bell.count` | the same | the same (gather) | `{user, memo}` → how many are new, beyond `limit` too; quiet rows are not counted |
| `bell.seen` | the same | the same (gather) | `{user, at}`, the moment the rows were asked for → `None`: what happened until then is no longer new |
| `people.blocked` | chat, with its setting `tell_blocked`, or the application or module with one's list of blocked members | forum, meetings (gather) | an account's number → the numbers of the accounts it blocked; all the answers count together |
| `people.named` | forum | hub, or any module with names in its texts (lookup) | `{texts, most, accounts, fresh}` → for each text the names after an @ in it, `[{start, end, id}]`. `most`: how many members at most in one text (5). `accounts`: `False` looks only among the names the application knows its people by (`people.find`), not those of the accounts (`True`). `fresh`: `True` where somebody is told by it: what was found a while ago is not used (`False`). Who may read the place is the asker's to look at |
| `people.page` | an application with a page for each member | hub (lookup) | an account's number → that page's path, or `None` |
| `people.unseen` | an application where a member may choose not to be shown as here | hub (lookup) | an account's number → `True`: named and counted nowhere among those here |
| `people.unseen_changed` | hub | that application (gather) | `{user_id, unseen}`: they chose otherwise; the open pages are told |
| `people.write` | messages, with `pairs` | any module that shows members: hub, forum (lookup) | an account's number → the address where one writes to it |
| `messages.circle` | an application | messages, with `pairs` (lookup) | `{user, other}` → `True` when the two have something in common |
| `messages.may_start` | an application | messages, with `pairs` (lookup) | an account's number → why it may not begin a conversation now, a string or one for each language |
| `messages.blocked` | an application | messages, with `pairs` (gather) | `{user_id, other_id, on}`: a member blocked another, or took it back |
| `hub.latest` | hub | an application's home page (lookup) | a request → the last line of each room its reader may read; `called`: the room's name, with its space's where that is apart |
| `hub.place` | hub | an application that answers `place.access` (lookup) | `hub:<slug>` → `{space, audience, made, closed, gone}` of any room there ever was (`space`: its key; `audience`: `space` or `team`), or `None` |
| `hub.here` | hub | an application's own pages (lookup) | a room's `slug` → the numbers of the accounts that have it open now, on whatever worker; `None`: no such room. Whether this reader may read the room is the asker's to look at |
| `meetings.audiences` | an application with parts for some of its members | meetings (lookup) | none → `[{key, label, scope}]`, whom a meeting may be made for; `place.access` then says who sees `meetings:<key>` |
| `meetings.next` | meetings | an application's home page (lookup) | a request → the meeting held now, or the next one, that this reader may see, or `None` |
| `place.access` | an application | hub, forum, meetings (lookup) | `{user, place, memo}` → `{read, write, judge, …}` ([above](#who-may-read-a-place)) |
| `place.wider` | the same | forum (lookup) | `{from, to}`, two places → whether some who may not read the first read the second |
| `place.team` | the same | hub, forum (lookup) | a place → the accounts whose names carry the team's mark there; no answer: by their rights |
| `reports.open` | an application with one page for all reports | hub, forum, chat (lookup) | a request → `{href, count}`, or `None` for who sees none |
| `keys.panel` | keys | auth (lookup) | none → the address that opens the panel with a passkey |
| `place.changed` | hub, forum, meetings | an application (gather) | an account's number, or `None` for all: what it may read has changed |
| `auth.rights` | auth | a module outside a request (lookup) | a `CurrentUser` → the same with the rights of its roles |
| `auth.roles_asked` | vouch | auth (gather), as the panel is opened by one with a role another site told of | `{user, now}` → nothing: that site is asked, and `nest_auth.entrust_from` told what it says |
| `vouch.roles` | vouch | an application's page of its team (lookup) | an account's id, or none for all → `[{user, site, title, roles, since, asked_at, silent_since, rests, until}]`: who has a role on another site's word |
| `vouch.ways` | vouch | an application's links to the sites it vouches to (lookup) | a request → `[{title, url}]`: a site's first page; for one whose role is told there, the way in that tells it |
| `hub.card` | an application | hub (lookup) | `{url, room}`, a web address in a message → `{title, note, colour}` to show under it, or `None` |
| `releases.of` | releases | any module that shows what is new (lookup) | a language, or none for the site's own → its `Releases`: `latest(n, name)`, `all(name)`, `names()` |
| `reports.waiting` | chat, forum, messages | the application (gather) | an account id → when each report of what they wrote was made, of those not judged yet: an application may keep the account from being deleted until then |
| `admin.waiting` | comments | admin (gather) | a request → `{module: count}` of what waits for the one who asks (a count for everyone may ignore it) |
| `admin.trail` | any module with pages in the panel | admin | a request → `[(words, address or None), ...]`, the breadcrumb below the menu's link |
| `admin.bottom` | any module | admin | a request → up to four `{href, title, here, count, icon, trouble}`, the phone's bottom bar |
| `admin.error` | admin | the host | `(request, exception)` → the panel's answer to a refused browser request, or `None` |
| `audit.acts` | any module whose acts are in the audit log | auth (gather) | none → `{code: "Words"}`, or `{code: ("Words", say)}` ([the audit log](audit-log.md#in-words)) |
| `audit.names` | any module with such things | auth (gather) | `(request, {(target, scope)})` → `{(target, scope): {name, href}}` |
| `audit.may_not` | an application | auth (lookup), as an act that judges begins | `(request, user, target, scope)` → why this one does not decide about that thing (a report passed to somebody above), in English, or `None` |
| `audit.find` | the same | auth (gather) | `(request, text)` → the targets a name typed may mean |
| `translations.save`, `translations.states`, `translations.check`, `translations.kinds` | translations | content, gallery | the editors' side of translated text |
| `translations.changed` | content | translations (gather) | `{subject, ids, locales}`: a translation was written |
| `redirects.request` | redirects | a module that answers old addresses itself | a request → a redirect response, or `None` |
| `redirects.moved` | redirects | content | `{source, target, note}`: a page moved, add a redirect |
| `wordpress.post` | content | comments (WordPress import) | an old WordPress post id → its entry |
| `module.removed` | seo, comments | the host (gather), on uninstall | a module's name: forget what was kept about it |

`module.removed` is gathered by Nest itself when an administrator uninstalls a module:
seo forgets what was said about its pages, comments the threads on its records.

## Fallbacks: paths a module stores

A module that serves addresses it stores rather than declares (a CMS page at
`/history/the-church/`, an old address to redirect) cannot add a catch-all route: it
would shadow every module mounted after it. Instead it registers a fallback, asked only
for a GET (or HEAD) that no route matched:

```python
def answer(request: Request) -> Response | None:
    db = request.app.state.nest.bindings.get("nest.db")
    r = service.find(db, request.url.path, request.url.query)
    if r is None:
        return None              # not mine: the next fallback, then 404
    service.hit(db, r.id)
    if r.status == 410:
        raise HTTPException(410)
    return RedirectResponse(r.target, status_code=r.status)


def setup(host: ModuleHost) -> None:
    host.answer("redirects.request", answer)
    host.fallback(answer, priority=-10)
```

Fallbacks are asked by `priority`, highest first, then in start order. The content
module uses `priority=10` and redirects `-10`, so a page that exists always wins over a
redirect pointing away from it. A fallback returns a response, or `None` to pass; raising
an `HTTPException` ends the search with that status. A blocking (plain `def`) fallback
runs in the thread pool.

## Shortcodes

Rich text may hold `[name attr="value"]`, answered by whichever module registered the
name. The gallery gives the content module's pages `[album slug="..."]` without either
importing the other:

```python
host.shortcode("album", lambda attrs, ctx: answer(by_attrs(attrs), ctx))
```

A handler receives the attributes as a dict of strings and a context (the request, or
what the module expanding the text passes), and returns safe HTML: it escapes what it
inserts. A handler that raises renders nothing, a shortcode nobody registered stays as
written, and a name is registered by one module only. Expansion happens only in text,
never inside a tag.

The maps module answers `[map]` and `[map slug="sat"]`; the content module answers
`[youtube id="..."]` and `[catlist id=3]`. A template expands text with the
`shortcodes()` global: `{{ shortcodes('[map]') }}`.

## Background tasks

A task that runs from startup until shutdown is an `async` function registered with
`@host.background`:

```python
@host.background(single=True)
async def watch_sites() -> None:
    await asyncio.sleep(5)  # let the site start first
    while True:
        seconds = max(60, int(host.settings.get("check_seconds") or 300))
        try:
            db = host.bound("nest.db")
            await run_in_threadpool(sites.check_all, db, host.state["seal"])
        except Exception:
            log.exception("watching the sites failed")
        await asyncio.sleep(seconds)
```

This is the keeper's, shortened: it asks every watched site how it is.

Under `nest serve` each worker runs a plain `@host.background` task.
`@host.background(single=True)` runs it in one worker of the workspace at a time, holding
a lock file in the workspace's `run/` folder: the others wait, and one takes over if that
worker stops. Use it for anything that must not run twice at once: a nightly clean-up, a
feed fetched every hour. Blocking work goes to `run_in_threadpool`, so the event loop
keeps serving requests. Tasks are cancelled at shutdown.

For one-off work at start and stop, `host.on_startup(fn)` and `host.on_shutdown(fn)` take
plain or `async` functions.
