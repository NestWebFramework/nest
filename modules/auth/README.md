<!-- nest:readme -->
# Accounts

Accounts with roles, sign-in and sign-out, server-side sessions on the bound database, and the dependencies other modules protect routes with.

**Version 0.15.1** · module · works with Nest `>=0.5,<1` · licence MIT

| | |
|---|---|
| package | `nest-auth` |
| name in a manifest | `auth` |
| category | admin |
| reference | https://nest-framework.org/docs/reference/modules/auth |

## Using it

In an application's `module.yml`:

```yaml
modules:
  - name: auth
    route: /auth
```

## Settings

| setting | kind | default |
|---|---|---|
| `after_register` | str | `/` |
| `sign_in` | str |  |
| `allow_registration` | bool | `False` |
| `first_account_admin` | str | `auto` |
| `unique_names` | bool | `False` |
| `hold_names_days` | int | `0` |
| `reserved_names` | str |  |
| `session_days` | int | `14` |
| `staff_session_days` | int | `3` |
| `staff_session_most_days` | int | `14` |
| `password_link_days` | int | `2` |
| `matrix_groups` | str |  |
| `min_password_length` | int | `10` |
| `login_attempts` | int | `5` |
| `lockout_minutes` | int | `15` |
| `account_attempts` | int | `3` |
| `address_attempts` | int | `20` |
| `registrations_per_hour` | int | `5` |
| `implies` | str |  |
| `grants` | str |  |
| `revokes` | str |  |
| `admin_only_permissions` | str |  |
| `panel_step` | bool | `False` |
| `roles_by_hand` | str |  |
| `panel_hours` | int | `12` |
| `panel_first_days` | int | `0` |
| `panel_leads` | bool | `False` |
| `judge_by_rank` | bool | `False` |
| `stop_most_days` | int | `0` |
| `audit_reasons` | bool | `False` |
| `audit_export_most` | int | `10000` |
| `handoff_key` | str | *(secret)* |
| `handoff_roles` | str | `keeper,admin,gamemaster,moderator,editor,viewer` |

What each does: the reference page, or the admin panel's Settings.
<!-- /nest:readme -->
## Roles, and what they may do to one another

Only an administrator acts on an account holding a role they do not cover (everywhere or in a
scope), gives a role above their own, or changes their own roles; the last active administrator
stays one. A role that gives no right (no permission, no page or settings opened to it by name, no
part in `implies`) does not count: it only marks an account.

`grants` adds to the modules' default permissions, `revokes` takes from them, and what
`admin_only_permissions` names no role but the administrator's holds, whatever the matrix says:

```yaml
config:
  grants: "moderator: issues.answer"
  revokes: "moderator: forum.boards"
  admin_only_permissions: "auth.accounts auth.matrix"
```

A session opened by the account's key alone (the keys module) does not reach the admin panel when
the account has a role that gives rights and another way in: its password, a hand-off, or what a
module answers for it (`auth.way_in`, the account's id).

## Staff accounts and the team

*The team* (`<admin>/auth/team`, permission `auth.accounts`) lists every account that a role gives
rights, or that is marked as staff: its role, whether it has a passkey, its last sign-in, whether it is
active, suspended or waiting for its password.

A staff account does the panel's work and nothing else. *New staff account* asks its name, email, role
(none above one's own; the administrator's is not given here) and why, and shows, once, a link with which
its holder sets the password: `/password#<code>`. The code is after `#`, so it reaches no server log; the
database keeps the hash of its secret half alone. The link works once, `password_link_days` long; a new one
(from the account's page) replaces it, and wrong codes count against the address (`address_attempts`).

Such an account:

- is signed in for `staff_session_days` after its last use and `staff_session_most_days` at most, however
  the session was opened;
- gets no key, and is neither cleaned up nor deleted by its owner: it ends by being suspended, which signs
  it out at once, with a reason, and leaves its name in the log;
- is offered, at its first sign-in, what a module has for it (`auth.first_sign_in`; the keys module: a passkey).

An account of the team may be marked as staff from the same page, unless a module knows it for a member's.
The mark is not taken off. An account's number is never given again, whatever became of the account.

What modules may answer or ask:

| | |
|---|---|
| `auth.staff` | asked with an account's id: whether it is a staff one (`CurrentUser.staff` says the same) |
| `auth.staff_refused` | answered with an account's id: why it may not be marked as staff, or nothing |
| `auth.first_sign_in` | answered with `{user, next}`: the page a staff account sees at its first sign-in, or nothing |
| `auth.fixed_rights` | answered with a list of `{label, roles, level, group}`: rights opened by a role's name, shown among the roles and rights as fixed |

*Roles and rights* (`<admin>/auth/matrix`) is read first; *Change the rights* opens its ticks, and saving
asks why. Its rows stand in the groups of the panel's menu, or as `matrix_groups` says
(`"people: auth. players.view; site: panel.settings"`; a name ending in a dot takes all that begin so). An
application words a role with `auth::<role>` and what it does with `auth::role:<role>` in its catalogues.

## Two accounts of one person made one

`join_accounts(nest, db, old, new)` gives `new` all that `old` has and removes `old`, in one transaction. The caller has
made sure both are the same person's: the vouch module does, on its page *I have another account here*. Each module moves its own rows
by answering `account.join` (see [lookups](../../docs/develop/lookups.md#two-accounts-made-one)); while one that answers `account.forget`
does not, no accounts are joined (`unjoined(nest)` names it). Refused (`JoinRefused`, its `code`): an account with any role given here, everywhere or in a part, a
staff one, a suspended one, the same one twice. The sessions of `old` end, with its password. Its name is held for `new` 180 days
(`auth_held_name`, migration `auth_0011`): `name_taken` counts it, so nobody else takes it or one that reads the same; it goes sooner with the
account. The log keeps both numbers and no name:
`accounts_behind(session, user_id)` gives an account's number with those made one with it, for whoever reads the log about a member. A row of stops
(`stop_most_days`, below) goes on over them.

## The panel opened apart

`panel_step` (off by default) asks one thing more before the admin panel: after signing in, the account opens the
panel on that device, at `<auth>/panel`, with a passkey (the keys module) or its password. It stays open there for
`panel_hours` (12), then asks again. Signing in with a password, the hand-off and the setting of a password open it by
themselves: they are the step. An account that comes in by another site's word (vouch) or by its key does not.

While the panel is not open, a session gives none of the rights of the account's roles, on any road: pages, JSON, live
pages, the moderation in the rooms and the forum. `CurrentUser.asleep` says so (`roles` still tells what is held). An
account with no role finds no panel at all: its addresses answer as pages that are not there. So does, to a helper, a page of
the panel that is not theirs (elsewhere 403); a module's own page of the panel raises `not_theirs(request)` for the same.

One who has neither passkey nor password sets the first way in only in the session that took up the role
(`let_enrol(db, token)`, seven days), and only while the account has none; more are added from an open panel. The
password set there opens the panel alone: the account has no email, so nobody signs in with it, nor is it changed on
the account's own page, only from an open panel. Wrong tries stop it for a quarter of an hour: three on one device
(`account_attempts`), and for the account from all its devices twice what one address may try, so that whoever has its key alone does not
keep its helper out.

**What was set before the role.** On such a site whoever had a member's key may have set a passkey of their own. So when
an account is given its first role that gives rights, on any road, the passkeys it has sign in as before but are no way into
the panel, its open sessions are shut, and it sets its first way as anybody new to the team (`auth_user.ways_from`; `ways_from(db, account)`
tells it to a module that keeps ways in, which answers `auth.passkeys` and `auth.passkey_end`). Accounts that had their role before auth 0.15 keep all of theirs: look through them on
their pages in *Accounts*, which list each with its device and day, and take off what the person does not know. A role changed, or taken away and given back, asks the step again.

**One's own.** With the panel open, `<auth>/panel` lists one's own passkeys and takes them off; the panel then closes on the other devices. The only way in of an account with
no email is not taken off. `nest auth set-password` ends the passkeys along with the sessions.

**The hours over while writing.** A form of the panel sent after `panel_hours` is not done: a page says so and shows what was written, to copy; with
nothing written, it leads to the step and back at once.

**Turned on over a team already there.** Whoever signs in with an email and a password gives it once more on a device they were in on; an
account of the keeper's comes from there again. A helper with nothing but a key would be left outside: with
`panel_first_days` (0, off) they may set the first way in so many days, from the devices they were signed in on when the
step was first seen on, and from no other. The log says when it began and for how many accounts.

**The administrator's link.** On a member's page in *Accounts*, *The way into the panel* makes a link (`<auth>/panel/way#…`) for one
with no email and no way in yet: a role given later, the first days over. It signs nobody in: opened where that
account is signed in already, it lets that session set the first way, within the hour. It works once, for
`password_link_days`, ends when the account's role changes, and only its hash is kept. *They lost their device* first signs the
account out everywhere and ends its passkeys and the panel's password; the role stays. Both ask why and are in the log. *The team* marks who has no way in yet.

**Outside the panel.** With `panel_leads` (off by default) `user.sleeps("forum.moderate")` says that a right is only waiting for the step: `require`,
`require_in`, `require_somewhere` and `require_role` then lead to it and back, instead of refusing. What was pressed is not done by itself
afterwards, and the step's page says so; a script reads a 403, htmx is told where to go. A route with rules of its own raises the same:

```python
from nest_auth import refusal, to_the_step

if not user.can("club.judge"):
    raise refusal(request, user, "club.judge")   # to the step, or 403 for who has no such right at all
```

A page says it with `{% with needs = ["club.judge"] %}{% include "auth/asleep.html" ignore missing %}{% endwith %}`: nothing for anybody else.

For an application's own page of the team:

```python
from nest_auth import entrust, held_by, let_enrol

held_by(db, uid)                                            # {("moderator", "club:chess"), ...}
entrust(nest, db, uid, {("editor", "club:chess")}, by=me)   # these roles and no others, at once
entrust(nest, db, uid, set(), by=me)                        # none: the panel shut everywhere, its ways in deleted
```

`entrust` refuses staff accounts and the administrator's role, and tells the open pages (`place.changed`).

**A role another site told of.** A helper on one site may be a helper on this one, in one part of it, by that site's word (the vouch
module's `roles_from`). Such a grant has a `source` and holds until a time; it is kept apart from those given by hand, which `entrust` and
the account's page change without touching it, and it is taken away only by who told it:

```python
from nest_auth import entrust_from, told_by

entrust_from(nest, db, uid, "north:12", {("moderator", "game:north")}, until, name="North")   # all that site says of them
entrust_from(nest, db, uid, "north:12", set(), name="North")                                  # nothing any more: the panel shut
entrust_from(..., opened=True)                              # they came by a browser with the panel open (`opened_here`)
told_by(db, uid)                                            # [Told(source, name, held, until, since)], .rests past its time
```

The first word of a site about an account that has anything else (a role given by hand, an email, another site's word) is written only with
`opened`: else `entrust_from` answers `None` and changes nothing (`waits_for_panel(db, uid, source)` tells beforehand). Without that, a
way into the panel set for one role would open the other's, and it may be somebody else's: whoever was let in by the first site alone.

It is never the administrator's nor one held everywhere, and is taken only where `panel_step` is on. Past its time it rests
(`CurrentUser.resting`): it gives nothing until it is told again. As the panel is opened auth gathers `auth.roles_asked`
(`{"user": id, "now": True}`), so that the module that knows the site asks it first. A suspended account loses it, one deleted too; of two
accounts made one it does not go on: it is told again. A site whose other roles come only so, or by a page of its own, names in
`roles_by_hand` (`admin`) the few that an administrator still gives on an account's page or with a new staff account.

## Whom one may judge

`judge_by_rank` (off by default): no moderator hides, keeps, or stops a member of a higher role than theirs, nor judges
what concerns themselves; a role held in a part of the site counts there. An application that passes reports from one step to
the next answers `audit.may_not`: what waits for somebody above is then decided by nobody below, on any road. `stop_most_days` (0: no limit) is the
longest a moderator without the right `auth.stop_longer` keeps somebody from writing: counted from the first of the stops that follow one another,
so none is made longer by giving it again, by lifting and giving it anew, from another module, or for what was written before it ended. One stop
is not shortened or lifted by a moderator when somebody of a higher role gave it.

A module that judges asks `by_rank` (whether the site goes by it), `may_judge` (to show the buttons), `stop_choices` (the lengths to offer), and before the act
`may_act_on`, `check_stop` and `check_anothers`. The forum and the chat do.

## A copy of an account's data

On an account's page in the panel, *A copy of their data* makes one JSON file for a member who asked for theirs: the account without its
password's hash, its devices, what was decided about it, and each module's part (`account.export`). Of what others wrote about the
member it says at most that they did. For an administrator alone, and in the audit log (`auth.copy`); if a module's part cannot be read,
no file is made. In code: `nest_auth.export.copy_of`.

## What is deleted by the day

Once a day, whether or not anyone signs in: the sessions that ended, the links for a password that ended, the marks of failed sign-ins past the
longest window, the hand-offs, the names held past their time. The audit log stays.

## The audit log

`<admin>/auth/audit` (permission `audit.view`) shows what the team did, and why. It is only added to: the
database's triggers refuse a change or a deletion, each start looks for them, and no page deletes a row.
`audit_reasons` makes every act of the panel ask for a reason; off, only those on the team's accounts and rights
do. `audit_export_most` is the most rows of one CSV file.

A row holds numbers and short values. Names are looked up when it is shown, and what a member wrote is in
`auth_audit_words`, erased with the account. A deleted account's name is kept, there too, only if it had done
something in the log. `nest auth`'s own commands are recorded.

Modules write in it with `nest_auth.act` and `nest_auth.record`, and name their acts by answering `audit.acts`,
`audit.names` and `audit.find`: see the documentation, *The audit log*.

## A session and its cookie

A session slides forward while it is used (`session_days`, or the span another module signed the
browser in for: a device's year), at most once an hour, and the answer to the request that slid it
gives the browser its cookie anew for as long. An answer that sets or deletes that cookie itself, or
that a shared cache may keep, is left as it is (the next slide renews it). With an engine process,
the worker that slides the session tells the engine, whose answer carries the cookie.

An event stream (`/_nest/events`) ends with the session that opened it. Each process looks every ten seconds at the sessions its
open streams came with and closes those of the ones signed out (in any process), expired, or whose account is barred or gone; the page
asks again and is refused. A process remembers who a session is for 30 seconds at most: signed out in another, a device is out
everywhere within that time.
