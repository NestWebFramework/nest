<!-- nest:readme -->
# Signing in from another site

One site vouches for its signed-in member to another, which signs them in without an email, a password or a name from the first.

**Version 0.4.0** · module · works with Nest `>=0.5.2,<1` · licence MIT

| | |
|---|---|
| package | `nest-vouch` |
| name in a manifest | `vouch` |
| category | community |
| reference | https://nest-framework.org/docs/reference/modules/vouch |

## Using it

In an application's `module.yml`:

```yaml
modules:
  - name: vouch
    route: /vouch
```

## Settings

| setting | kind | default |
|---|---|---|
| `slug` | str |  |
| `vouch_to` | str |  |
| `vouch_from` | str |  |
| `keys` | str | *(secret)* |
| `subject_secret` | str | *(secret)* |
| `sign_in` | str |  |
| `stay` | str | `/` |
| `new_accounts_per_day` | int | `20` |
| `roles_to` | str |  |
| `roles_from` | str |  |
| `waits_to` | str |  |
| `waits_from` | str |  |
| `role_ask_minutes` | int | `5` |
| `role_idle_minutes` | int | `30` |
| `role_hold_minutes` | int | `60` |
| `role_enrol_hours` | int | `24` |
| `role_answer_seconds` | int | `5` |
| `role_asks_per_minute` | int | `120` |
| `private_networks` | bool | `False` |

What each does: the reference page, or the admin panel's Settings.
<!-- /nest:readme -->
## How it works

Two sites, each with this module: the **issuer**, where people have accounts, and the **receiver**, which they come in to.

1. The receiver's sign-in page (`GET <route>/`, or your own page: see below) lists the sites it trusts. `GET <route>/start/<site>`
   keeps a random state in this browser's cookie and sends it to the issuer.
2. The issuer (`<route>/ask`) has the person sign in if they are not, then says what the other site learns of them and what it does
   not. Their *yes* is a form with the usual token; a *no* goes to `stay`.
3. The browser goes back, only ever to the address written in the issuer's settings, with a signed note: who vouches, to whom, a
   number for the member, the state, an end a minute away, a nonce. Nothing else.
4. The receiver (`<route>/back`) checks the signature with the key of the site this browser went to, both names, the end, the state
   against the cookie, and that the note was not used. One that came to another browser is used up by it. A member it knows is signed in. For a new one it makes an account with no
   email and no password, and asks for the name others will see (`<route>/name`, by the accounts module's rules: its
   `reserved_names`, and nobody else's name); they are signed in once they have one.

**"I already have a name here."** The page of the name offers a new member the other sites that are open (none: no offer). They go
to one as usual; if it knows them here by a name, a page asks whether to link the new site to that name (`<route>/have`). Yes: the
new site opens that account, the one made for them a moment before is gone, and they are signed in. A no, a member unknown here, a
closed account or one with a role, a quarter of an hour gone: nothing is linked and nobody signed in, and the page of the name waits
as before (for its own quarter of an hour, never longer). The question is this browser's, and answered once. Only an account that
was never come in to is given up so: one with a name, a password, another site or a session behind it stays as it is.

Someone signed in already is asked whether to link the site to their account (`<route>/link`). `<route>/linked` lists an account's
sites, each to unlink, except the last way in.

**"I have another account here."** One who already made two accounts, one from each site, can make them one (`<route>/join`, linked from
`<route>/linked`). They are signed in as the one that stays; a form of this page, never a link, sends them to the site that opens the
other, which vouches for it as usual; back here a page names both accounts, says what happens and asks once more, with a box to tick
(`<route>/join/sure`). At the yes everything of the other is the first's, and the other is gone (the accounts module's `join_accounts`). The way there and
the question belong to this browser and this sign-in, end in a quarter of an hour and are answered once. Not for an account with a role given here, one closed or
suspended, or the very same one. Where one of the two has a role by another site's word, more is asked than a sign-in that opens none of it: the panel open
here for the account that stays, a note that tells the role for the other. A mute does not stop it: it goes on with the account that stays. Where a module could not move its part, the page is not there.

## Setting it up

The key of a pair is the same at both ends, random, at least 32 characters (`openssl rand -hex 32`), and only in the environment.

The issuer, "north":

```yaml
modules:
  - name: vouch
    route: /vouch
    config:
      slug: north
      vouch_to: "club | The Club | https://club.example/enter/back"
```

```sh
NEST_NORTH__VOUCH__KEYS="club=<the key>"
NEST_NORTH__VOUCH__SUBJECT_SECRET="<another random text>"
```

The receiver, "club":

```yaml
modules:
  - name: vouch
    route: /enter
    config:
      slug: club
      vouch_from: |
        north | North | https://north.example/vouch/ask | on | the first one
        south | South | https://south.example/vouch/ask | off | later
```

```sh
NEST_CLUB__VOUCH__KEYS="north=<the key>"
```

`NEST_<APP>__VOUCH__VOUCH_TO` and `…__VOUCH_FROM` take the same lists, their entries separated by semicolons. In production the
addresses are https. What does not hold stops the start; a site without a key is off, said in the log.

> [!WARNING]
> `subject_secret` must live as long as the accounts: with another one every member is a stranger at the other site. A site begun
> anew (a new database, its account numbers given again) needs a new one, or its new members would be taken for the old.

## What a helper is trusted with, told too

Off unless both sites are set so. Whoever looks after the issuer may then look after a part of the receiver, for as long as they do it
there: nobody gives them a second role by hand, and nobody has to remember to take it away.

The issuer says which of its roles are told, to which site and by which word (one word is told, the first that fits):

```yaml
      roles_to: "club | admin = keeper, keeper, gamemaster = moderator, moderator, editor"
```

The receiver says in which part of it a site's words are roles, and which words it takes. Its panel must ask a step of its own (auth's
`panel_step`), or it takes none; it needs the package `nest-releases`, which asks other sites with care:

```yaml
      roles_from: |
        north | game:north | keeper, moderator, editor
```

- **The member reads it first.** The question before going says it in one line, and only to those who have such a role. The word goes in
  the signed note when that line was on the page they said yes to. It is told only from a session that could open the issuer's own panel: one
  opened by the account's key alone tells nothing, nor one whose panel is not open where that asks a step of its own.
- **What the receiver makes of it.** A word that is not in its list is dropped. The role is held in that part of the site alone, never
  everywhere, and is never the administrator's; an administrator who comes in so gets no other. It is kept apart from a role given by hand
  (auth's `Grant.source`), and gives nothing until the panel is opened on that device. On an account that has anything else (a role by hand, an
  email, another site's word) a site's first word is taken only with the panel open on that device; else they are told to open it and come in again. Who has neither passkey nor password sets the first
  one from the sign-in that told the role, within `role_enrol_hours`; not when somebody at the receiver gave them a role by hand.
- **It follows the issuer.** The receiver's server asks the issuer's (`<route>/role`), with a question signed for that member and that
  address: as the panel is opened, every `role_ask_minutes` while it is open somewhere, every `role_idle_minutes` otherwise. Another word
  changes the role and shuts the panel; `none` takes it away, with its ways into the panel. An answer never begins a role: only a note does. So one
  who is signed in here already when they are made a helper there comes in once more: `vouch.ways` leads them by that way, and `<route>/linked` offers it.
- **When the issuer is silent**, or answers with anything but a word, the role holds `role_hold_minutes` from the last answer, then rests: it
  gives nothing, shields nobody from being judged, and wakes at the next answer. The panel's page says so.
- **The address `<route>/role`** answers the server of a site in `roles_to` alone, about a number of that site's members, with one word or
  `none`; `none` too for a number that is nobody's and for one the application bars (`vouch.refused`), 404 to anybody else, 429 past `role_asks_per_minute`. No names, no list. The logs keep
  neither the numbers nor the keys.
- **It ends** with the link between the two accounts, with the account (deleted, suspended, joined to another), and when the setting no longer
  names the site. All of it is in the audit log, the site's title as who did it (`auth.role_given`, `role_changed`, `role_ended`, `role_left`).

## How much waits for them there

Off unless both sites are set so. A member who came from the issuer may have something waiting at the receiver (answers); the issuer's pages
may then show how much: a number, never the words nor who wrote them.

The receiver names the sites that may be told, and its application says how much waits for an account:

```yaml
      waits_to: "north"
```

```python
host.answer("vouch.waits", lambda user_id: how_much_waits_for(user_id))
```

The issuer names the site it asks (one; its address in `vouch_to` ends in `/back`; it needs the package `nest-releases`):

```yaml
      waits_from: "club"
```

- **Only after a yes.** `vouch.waits()` in the receiver's templates lists the sites that may be told (`slug`, `title`, `on`: true, false, or
  none when not asked yet), to ask once and to keep a switch: a form to `vouch.waits_at` with `site`, `answer` (`yes`, `no`), `next` and the
  token. A site not answered about yet is in the list only once its server has come for the numbers, so nobody is asked for what would not be
  shown. A no, or the link taken off, ends it at once.
- **Between the servers.** The issuer's server asks for all of them together (`<route>/waits`, signed with the pair's key), at most once in 45
  seconds and only while somebody there has a page open: it names nobody, so the receiver does not learn who is there. The answer has the numbers
  of those who said yes and have something waiting, 99 at the most. It is kept in memory alone.
- **For a page.** `<route>/waiting` gives the one signed in at the issuer their number, `{"n": 2}`; 0 when the other site is silent.

## Its looks and words

An application restyles a page with its own `templates/vouch/ask.html`, `name.html`, `have.html`, `enter.html`, `link.html`,
`linked.html`, `join.html`, `sure.html` or `refused.html`, and rewords any of them in its catalog (`"vouch::Yes, go": "…"`). `ask.html` has the blocks `learns` and
`learns_not` (list items) and gets `role` (`word`, `name`; none for who has no role that is told) and `kept` (why a helper's role is not told from this
session: `key`, `asleep`; else empty), `name.html` the blocks `about`, `have` and `after`. Two sites with one title are
told apart by their notes where a page asks about one. The titles and notes of the sites go through the catalog
too. Keep the forms of `ask.html` (`to`, `state`, `answer`, and `role` with the word when there is one: without it no role is told) and `sure.html` (`word`, `both`, `answer`) as they are, with the token.

Every template has `vouch`: `vouch.enter`, `vouch.name`, `vouch.linked` (addresses), `vouch.join` (the page that makes two accounts one; empty where there is none), `vouch.sites()` (`slug`, `title`, `note`,
`open`, `start`; add `?next=/a/path` to `start`), and `vouch.waiting()`: at the issuer, the site a member was on the way to when
they were sent to sign in (`title`, `url`, else none), for a way on where signing in led elsewhere than `?next=`.

## For other modules

| lookup | |
|---|---|
| `vouch.refused` | **answered by the application**: an account's id → `True` when it is barred in the application's own way and must not be vouched for, else `None`. Asked at the *yes*, in the engine process where there is one, and when another site's server asks for their role, in any process: do not need there what only the engine knows |
| `vouch.stays` | **answered by the application**: an account's id → `True` while its links may not be taken off (nor moved, see above), else `None`: one kept from writing would come back by the site taken off, as a new account |
| `vouch.sites` | the sites one may sign in from, as `vouch.sites()` |
| `vouch.identities` | an account's id → its linked sites (`id`, `iss`, `created_at`) |
| `vouch.to` | the open sites this one vouches to, by short name: their titles |
| `vouch.roles` | an account's id, or none for all → who has a role on another site's word: `user`, `site`, `title`, `roles`, `since`, `asked_at`, `silent_since`, `rests`, `until` |
| `vouch.ways` | a request → `[{site, origin, title, url}]`, where the member goes from here: a site's first page; for one whose role is told there, the way in that tells it (known where the address in `vouch_to` ends in `/back`) |
| `vouch.way` | `{"request", "site", "next"}` → `{title, url}`: the address takes the member of this site signed in to that page there, whether or not they are signed in there already; none when that site is off |
| `vouch.waiting` | an account's id → how much waits for it on the site of `waits_from` |
| `vouch.waits` | **answered by the application** at the other end: an account's id → how much waits for it here |
| `vouch.call` | for this site's server to ask one of those sites (`vouch_from`) for something it tells it alone: `{"site": "north", "path": "/a/path?x=1"}` → `url`, `headers`, `title`; none when that site is off |
| `vouch.caller` | at the other end, a request → the short name of the site (`vouch_to`) whose server asks it, else none: signed with the pair's key, for this very address, within a minute and a half. Only for an address that tells and changes nothing: it could be asked again within that time |

It answers `auth.roles_asked` (the panel is being opened: the issuer is asked there and then), `account.forget`, `account.join` and `account.export`; whoever deletes an account asks the first. The notes used are
deleted once a day, after they could no longer be shown again.

## What it does not do

An account inactive at the issuer is not vouched for; one inactive at the receiver stays closed, whatever a note says. No site can
be linked to an account with a role that gives rights, and a staff account or an administrator's is never signed in by a note:
another site's word would open all they may do. It is otherwise where auth's `panel_step` is on, for that word then opens none of it:
who looks after the site links another one themselves, signed in and with the panel open on that device, and comes in by it as any
member until they take the panel's step. A staff account never does. The access log keeps this module's addresses without what follows `?`; a proxy in
front should be told the same. It has limits by address (sign-ins begun, notes refused, new accounts) and by account (notes, names).
