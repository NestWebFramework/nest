---
title: "The audit log: what the team does, kept for good"
description: "nest_auth.act and record; a reason for each act; members' words that can be erased; naming a module's acts; an account's own acts on its page; rows copied from another log."
---

# The audit log

What those who run a site do from the panel is kept in one log, `auth_audit`: who, what, to whom, when, why,
and what was before and after. The people with the permission `audit.view` read it at `/admin/auth/audit`.
It is **only added to**: no page deletes a row, for any role, and the database itself refuses to change one.

A module that lets the team do something writes in it. This page is all it needs to know.

## Around an act: `act`

```python
from fastapi import Form
from nest_auth import act, require


@admin.post("/{item_id}/price")
def set_price(request: Request, item_id: int, price: int = Form(...), user=Depends(require("shop.price")),
              db: Database = bound(Database), _: None = Depends(csrf_protect)):
    item = service.item(db, item_id)          # first what may be wrong with the question: 404, 403
    with act(request, user, "shop.price", f"item:{item.id}", level="danger", before=item.price, after=price):
        service.set_price(db, item.id, price)
    return RedirectResponse(..., status_code=303)
```

**No row, no act.** The row is written as the `with` opens, before anything is done; if it cannot be, the
block does not run and the answer is a 503. When the block ends well there is nothing more to write. Else a
second row says what came of it, and the page shows the two as one line:

| What happens in the block | The log says |
|---|---|
| it ends | done |
| an `HTTPException`, an `AccountError` or a module's own refusal (a `ValueError` with a `message`, as `ForumError`) leaves it | refused, with its text, translated by the module's catalog |
| `a.refused("sold out")` (`with act(...) as a`) | refused, with that text; the block goes on |
| any other exception | broke off: part of it may be done |
| `a.done(after, before=, target=, account=)` | done, with what only the act could tell: the number a new thing got |

The exceptions go on their way: `act` only writes them down. A server that stops between the first row and the
act leaves a line that reads as done: the log may say too much, never too little.

In an `async` handler it is `async with act(...)`: the rows are written off the event loop. Where the act ends
elsewhere (another thread), `a = act(...).open()` before it and `a.close()`, or `a.close(error)`, after.

```python
async with act(request, user, "shop.new", "item", reason=form["why"]) as a:
    number = await run_in_threadpool(service.new_item, db, name)
    a.done(name, target=f"item:{number}")
```

| Argument | |
|---|---|
| `action` | the act's code, `<module>.<what>`: 120 characters, never changed once in use. The permission it needs is a good one, where one act has it |
| `target` | `kind:number`, such as `item:12`; no names. `account:7` says by itself which account it concerns |
| `account` | that account's number, where the target is another thing of theirs |
| `before`, `after` | short values: numbers, states, codes |
| `words` | what a member wrote or was called: see [below](#what-members-wrote) |
| `scope` | the part of the site it was done in, where there are several (the same as the permission's scope) |
| `level` | `read`, `write`, or `danger` for a grave one: money, rights, what cannot be undone |
| `reason`, `judged`, `ask_why` | why: the next section |

## Why

`act` takes the reason from the form's field `why`. The panel's macros draw it:

```jinja
{% import "admin/ui.html" as ui with context %}
<form method="post" action="…">{{ csrf_field }} … {{ ui.why() }} <button>{{ _("Save") }}</button></form>
```

Whether an act may be done without one is the site's choice, auth's setting `audit_reasons` (off). Off,
`ui.why()` draws nothing and an empty reason is taken. An act too grave for that asks always, in both places:
`ui.why(always=True)` and `act(..., ask_why=True)`. One that has nothing to explain (a person's own account, a
download) says `ask_why=False`.

- A form without the field still works, and a table with a button in each row is better so: the panel asks for the reason on a page of its own and sends the same
  values again. So does a button sent by htmx. (Files, and the fields that hold secrets, cannot be sent again: draw `ui.why()`
  in such a form.)
- A reason with an email address in it is refused, as is one over 500 characters.
- A **reported message** kept or hidden is judged from a short list: `ui.judged()` draws it (the field
  `judged`), `act(..., judged=form["judged"])` keeps the key. The keys are `nest_auth.audit.JUDGED`: `insult`,
  `threat`, `advert`, `nothing`. The list ends with *another reason…* (the key `other`, never kept): then one's own
  words are asked for, on any site. A form with a button that needs no reason beside those that do: `ui.judged(must=False)`.

**Which acts ask.** One done to a person or to what a person wrote: hidden, shown again, deleted, changed by another,
stopped from writing, shown to everyone. Not the everyday ones (an answer, a state, a comment let through), nor
the site's own writing (pages, menus, categories): these say `ask_why=False`.

A page outside the panel (the forum's own) asks by itself: `nest_auth.asks_why(nest)` says whether the site wants
reasons, and an `ActRefused` with `needs_why` is answered with the module's own page, as `nest_forum.acts.Asking` does.

A handler that takes JSON gives `reason=` itself. Where there is no reason the answer is `ActRefused`, an
`HTTPException` with status 400, whose `message` and `params` are the text to translate.

## Who may judge whom

`act(..., judges=True)` (or `judges=<account>`, where the row concerns another) marks an act that decides about the account it concerns: a reported message kept or hidden,
a member stopped from writing or let write again. The application may keep one of the team from judging their own case: it
answers the lookup `auth.may_not_judge`, asked `(request, user, account)`, with the reason in English (translated when shown),
or None. Then the act is not done, the answer is an `ActRefused` (403) and the log has its *refused* row. An answer
that fails stops the act too. With nobody answering, nothing changes. Where it is the thing itself that waits for somebody else (a
report passed to a higher step), the application answers `audit.may_not`, asked `(request, user, target, scope)`, in the same way.

## What members wrote

The log is kept for good; what a member wrote is theirs and must go when they ask. So a row holds **no name, no
email and no text of a member**. Names are looked up when the page is made. A text that must be seen later (a
message taken down) goes in `words`:

```python
with act(request, user, "shop.review_hide", f"review:{r.id}", judged=judged, account=r.user_id,
         before="shown", after="hidden", words=(r.text, "")):
    service.hide(db, r.id)
```

`words` is `(before, after)`, kept in a table of its own under `account`, which must be given: that is how
they are found again. Without an account (a guest's comment), or with one gone already, only the fingerprint is kept: nothing
would ever erase the text. When the account is deleted they are erased with it, and the page says so; the row stays.
A module that forgets a member without deleting the account calls `nest_auth.audit.erase_words(db, account)`. The row
holds a fingerprint of the words, made with a salt that is erased with them.

An email that slips into any value is replaced with `(email)`; it is a net, not a way to work.

## In words

The rows hold codes. The words are the module's, given in its `setup`:

```python
def _shown(s, before, after):
    """The two values in words: s._ translates with this module's catalog, s.act(code) names an act."""
    return s._(before), s._(after)

host.answer("audit.acts", lambda _key=None: {
    "shop.price": "Price changed",
    "shop.review_hide": ("Review hidden", _shown),
})
```

What was done, in the past, in English, with its translations in the module's catalogs (list the texts there:
no tool finds them in this table). An act nobody names is shown by the label of the permission of the same name, else by its code. Name the
old codes too when one is changed: their rows stay. A code that is also a permission's name speaks for both (a right given is
told by the same words): only where the act is that very right.

A few helpers write the usual answers:

```python
from nest_auth import by_field, changed, in_words, numbered

before, after = changed({"price": 3, "name": "Bread"}, {"price": 4, "name": "Bread"})   # "price: 3", "price: 4"

host.answer("audit.acts", lambda _key=None: {
    "shop.price": ("Price changed", by_field({"price": "Price"})),          # what changed(...) made, by its labels
    "shop.review_hide": ("Review hidden", in_words({"new": "Waiting"})),    # states, each by its words
})
host.answer("audit.names", numbered("shop", {"shop.review": "Review {n}"}, opens))  # things called by their number
```

| Lookup | Asked with | Answers |
|---|---|---|
| `audit.acts` | nothing | `{code: "Words"}` or `{code: ("Words", say)}` |
| `audit.names` | `(request, {(target, scope), …})` | `{(target, scope): {"name": …, "href": …}}` for the kinds the module knows; `href` may be left out, and is given only where the reader may open it |
| `audit.find` | `(request, text)` | the targets a reader may mean by a name typed: `["item:12"]` |

Ask the database once for all the targets given, not once for each: a page has fifty.

## Outside a request, and a few more

```python
from nest_auth import record
from nest_auth.audit import copy_in, keep

record(db, "nest shop", "shop.price", "item:12", before=3, after=4)   # a command: it names itself
keep(session, user, "shop.price", "item:12", after=4)                 # in a transaction already open
copy_in(db, "shop.log", ({"at": r.at, "user": None, "action": "shop.price", "target": f"item:{r.item}"} for r in old))
```

- `record` writes one row, of something **already done**: for commands and jobs. From the panel use `act`.
- `copy_in` brings the rows of another log, with their own times, all or none and only once for each source: it may be called at
  every start. It answers how many it brought.
- An account's own page shows what was done about it (`from nest_auth import audit_page`): `audit_page.about(db, account=7, targets=[...])` gives the rows,
  and `lines(request, db, rows)` their words, a mapping for each (`at`, `who`, `what`, `whom`, `why`, `before`, `after`,
  `outcome`, `said`, `erased`). The page that shows them says who may see it: `user.can("audit.view")`.

## No act forgotten

`tests/test_audit_walk.py` walks over the source of Nest's modules: each route that changes something (`post`, `put`,
`patch`, `delete`) must reach `act`, `record` or `keep`, itself or through the module's own functions, or stand on the
test's lists with why it does not: a member's own acts, a page that only shows what would be written, and the
modules still to be done. A new route that writes nothing fails it.

## The guard

Triggers on the table refuse `UPDATE` and `DELETE` (and `TRUNCATE` on PostgreSQL). Each start looks for them: if they are gone
they are put back, the server's log says so, and so does a row of the audit log. While they cannot be put back, the log's page
warns. MariaDB has no guard here.

A migration of `auth` that must change old rows takes them off and puts them on again (`nest_auth.audit_guard`, `take` and
`put`). Nothing else does, a test neither: to begin with an empty log, make a new database. `nest backup`,
`nest restore` and the move from SQLite to PostgreSQL carry the rows and the guard
([Backups and upgrades](../operate/backups-and-upgrades.md#the-audit-log)).

Whoever owns the database can still take the guard off by hand: it keeps the site's own code and its team from changing
the past, not the server's administrator.
