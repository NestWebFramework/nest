<!-- nest:readme -->
# Hub

A community's rooms over the chat: spaces, unread marks, who is here, live messages.

**Version 0.4.0** · module · works with Nest `>=0.5.6,<1` · licence MIT

| | |
|---|---|
| package | `nest-hub` |
| name in a manifest | `hub` |
| category | community |
| reference | https://nest-framework.org/docs/reference/modules/hub |

## Using it

In an application's `module.yml`:

```yaml
modules:
  - name: hub
    route: /hub
```

## Settings

| setting | kind | default |
|---|---|---|
| `keep_days` | int | `90` |
| `title_most` | int | `40` |
| `about_most` | int | `100` |
| `rooms_most` | int | `20` |
| `pinned_most` | int | `120` |
| `grouped` | bool | `False` |
| `smileys` | bool | `False` |
| `mentions` | bool | `False` |
| `first_days` | int | `0` |
| `last_words` | bool | `False` |
| `quiet_days` | int | `0` |
| `sign_in` | str |  |

What each does: the reference page, or the admin panel's Settings.
<!-- /nest:readme -->
## The rooms

Written in the application's own `module.yml`, in the order they are shown:

```yaml
hub:
  spaces:
    - title: {ro: Clubul, en: The club}
      rooms:
        - {slug: news, title: {ro: Noutăți, en: News}, about: What is new., colour: blue, write: staff, read: everyone}
        - {slug: lounge, title: Lounge, about: Talk about anything.}
```

| key | |
|---|---|
| `slug` | its address, `/<route>/lounge`, and its key in the chat, `hub.lounge`: changing it leaves the messages behind |
| `title`, `about` | a string, translated by the application's catalogs, or one for each language |
| `colour` | a name: `slate` (the default), `blue`, `green`, `orange`, `red`, `purple`, `teal`, `brown`, or one the application's stylesheet gives (`.hub-c-<name> { --hub-c: ... }`) |
| `read` | `members` (the default), `everyone`: visitors too, or `staff`: those with the permission `hub.team` (moderators and editors); for the others there is no such room |
| `write` | `everyone` (each member who reads it, the default), or `staff`: those with the permission `hub.announce` (moderators and editors) |
| `keep` | `true`: never closed while the site runs ([below](#rooms-made-while-the-site-runs)) |

A space with `apart: true` has a world of its own: beside one of its rooms the list shows it and the spaces that are not
apart, never the others that are. The list's own page has them all. In the list of the last messages, in the reports and in the browser's
tab its rooms go by both names, "The club · General talk": each space may have a room called so.

A space with a `key` (small letters, digits and `-`, never changed after) may be given rooms while the site runs.

A room written wrong stops the start and says why.

## Rooms made while the site runs

An application with a page for it may make, rename, move, close and open again rooms, without a new version. The hub itself has no such
page, and a site that calls none of this has its rooms as written.

```python
from nest_hub import RoomError, keeping

nest = request.app.state.nest
room = keeping.make(nest, "club", {"en": "The garden", "ro": "Grădina"}, {"en": "Flowers and trees."}, audience="space")
keeping.change(nest, room.slug, title={"en": "The orchard"})   # about=...; what is not given stays
keeping.move(nest, room.slug, "up")                            # or "down"; False: there is no further
keeping.close(nest, room.slug)
keeping.reopen(nest, room.slug)
keeping.may(nest, room.slug)       # up, down, close, reopen: for the page's buttons; why: what keeps it from being closed
keeping.spaces(nest)               # the spaces with their rooms, the closed ones last
keeping.texts(nest, room.title)    # by language, as a form to change it is filled
keeping.gone_at(nest, room)        # until when a closed one is there
```

- **Nobody's rights are asked there**: whoever calls has asked whether this member may, and writes the audit log. They ask the database: call
  them from a plain route, not from an async one.
- A `RoomError` says why not: `code`, and `key` with `params` to translate (`translator(request).scoped("hub")[0](e.key, **e.params)`).
- **A name** is one line of at most `title_most` characters, needed in the site's own language, a description of at most `about_most`; nothing invisible stays in them, nor
  what turns the direction of a text. Two rooms of a space are not called the same in any language. A space holds `rooms_most` rooms.
- **The address** is made of the name and stays when the name changes. No room is ever given the address of another, though that one is long gone: rows of
  `hub_room` are never deleted. A second room of the same name gets a number, which tells that there is, or was, another: where the rooms of one part are
  not to be known in the others, give each part a beginning of its own (`make(..., under="club")`: `/club-the-garden`).
- **Who reads it** is chosen as it is made, for good: `space`, the members, or `team`, those with `hub.team`. An application that answers `place.access` decides for
  these rooms as for all; `host.lookup("hub.place", "hub:<slug>")` tells it `{space, audience, made, closed, gone}` of any room there ever was.
- **Closed**: nobody writes, by any road; the room stays in the list, marked so, for `keep_days` more, and may be opened again. What was said in it is read,
  reported and hidden meanwhile, each message until it is deleted, `keep_days` after it was written, as in every room. Then the room is
  gone: in no list, and its address answers as one that never was. Never closed: a room `keep: true`, and the last open one of a space in which its
  members write (one with `write: staff` does not stand for it).
- One of the `module.yml` may be changed, moved and closed too: only what was changed is kept, the rest follows the file. Once a room is made or moved in a space, the
  order of its rooms is the kept one; one written in the file later stands after the one before it there.
- The pages open at that time hear of a new room's messages at once; those of a room closed or opened again are loaded again. The other workers are told over
  `nest.pubsub`, or see it within a few seconds.

## A line pinned at the head of a room

What everyone who comes in should see first, "An evening by the fire: Thursday, at 20": one line for a room, plain words, for whoever reads the room.

```python
keeping.pin(nest, room.slug, {"en": "An evening by the fire: Thursday, at 20", "ro": "..."}, to="/meetings/7", until=ends)
keeping.unpin(nest, room.slug)
keeping.pinned(nest, room)         # the line now, or None: its day may have passed
```

- `to`: a path of this site, or none; an address elsewhere is refused. `until`: a moment in UTC, without a zone, when it goes by itself. At most `pinned_most` characters. What stands before the first ": " is bold.
- Another line takes its place. It is seen as a page is opened, not brought live. A closed room keeps its own and is given none.
- For the application's own form: `pin=keeping.pin_fields(request, room)` and `{% include "hub/_pin_fields.html" %}` between its own `<form>`, token and button, then `keeping.pin(nest, room.slug, **keeping.pin_typed(request, form))`: the day
  and hour are the site's own (`application.timezone`), and an address copied from the browser's bar is taken as its path. After a `RoomError`, `pin_fields(request, room, form)` has what was typed. As with the rooms,
  whether this member may is for the caller to ask, and the audit log for it to write.

## How it works

The messages are the chat module's: its limits, blocks, reports and mutes, and its *Chat* page in the admin panel.
Include it too; a route is optional (`- name: chat`). `timezone`, `history`, `max_length`, `per_minute` and
`mute_hours` are its settings.

**Pages.** `/<route>/` lists the rooms (with the last line of each beside, on a computer), `/<route>/<slug>` is a room: rooms,
messages, who is here. On a phone the list and the room are pages of their own. Everything is done by links and forms;
`hub.js` adds what comes live.

**Unread.** For each account and room, the last message read; at a member's first visit all that was said before counts as read. Opening a room moves its mark; while it stays open the page says
now and then how far it was read, and these are written together every five seconds, only where they moved. Another
worker counts them after that.

**The list with its last words**, with the setting `last_words`: under each room's name who spoke last, their first words and when ("5 min ago", "19:06", "yesterday", "18 Dec."), never of somebody the reader blocked, nor of a message hidden or
deleted: the one before it then. Over the list, how many are here now in all the rooms its reader reads; beside a room, by name, only those who are in it. With `quiet_days` too, the rooms where nothing was said for so many days are
folded at the end under *Quieter (3)*, and come out by themselves when something is said there; the room one is in, one with something new and one just made never are, and where all are quiet none is. It is kept by `rooms.js`
from the page's one connection, without a question for each message. The list's own page is then the list alone, on a computer too. The questions to the database are as many for thirty rooms as for three.

**Live.** One connection a page (`hub.live.<slug>`). What a page is sent is chosen on the server, for its reader: other rooms'
messages only as "one more", nothing of whom they blocked, and a hidden or erased message is taken off. An account
barred, or whose sign-in ends, while its page is open hears nothing more within a minute. A member has twenty live pages at most;
those beyond work without it.

**Who is here**: the members with a page open, or loaded in the last 75 seconds. Names only, no times, in memory, never in the
database; visitors neither see it nor are in it. An application where a member may choose not to be shown answers `people.unseen` (an account's number → `True`): they are then on no list and in no number,
on any worker; after they chose otherwise it gathers `people.unseen_changed` (`{user_id, unseen}`), and the open pages are told at once. A failed answer counts as `True`. `host.lookup("hub.here", slug)` gives the numbers
of the accounts in a room now, without them; who may be told of it, and whom that reader blocked, is for whoever asks to look at.

**The team's rooms** (`read: staff`) are nowhere for the others: not in the list, the counts, `latest` or the live messages, and
their address answers as one that never was. One whose role is taken away while the room is open is out within a minute. Their
reported messages are shown, on the *Chat* page, only to moderators who read them. What a moderator hides there stands in the audit
log, for those who read the log.

**Who reads each room, said by the application.** One that answers `place.access` (see
[lookups](../../docs/develop/lookups.md#who-may-read-a-place)) decides for every road to a room: the page and its address, the list, the
counts, `latest`, the live messages, the chat's own addresses. A room one may not read is then nowhere, for a visitor too (no way to
sign in is offered in its place). Who reads a room stands under its name and at the writing box. When what a member may read
changes, `gather("place.changed", user_id)` closes their pages at once, on every worker with `nest.pubsub`.

**Those who look after a room** hide its messages and keep members from writing from a message's menu, and find what was
reported in their rooms at `/<route>/reports`, without the admin panel; where the application gives them a part of the site
(`scope`), a mute of theirs holds in that part alone.

Where the application has a page of its own for all reports, it answers `reports.open` (a request → `{href, count}`, or `None` for who
sees none): the link to the reports leads there. It may also say who the team of a place is (`place.team`), for the mark beside their
names; without that answer, those who hold `hub.team`.

**Something to say, brought from another page**: `/<route>/<slug>?say=<text>` opens the room with the text in the writing box, after what was not sent there, if there is any; it goes when one presses Send, never by itself. An application's `hub/_beginning.html` stands
after the last message, for a member who may write there (it knows `room`: `slug`, `title`); a link of this kind in it puts its words in the box without leaving the page. Where it says nothing it is not on the page, and it goes with
one's first message.

**What was written and not sent** stays in the browser's tab, for that room and that member: it is in the box again when the page is, also after a sign-in that ended meanwhile.

**Emoji** (`smileys`): a typed `:)` is shown as an emoji, in what was written before too, in the words quoted and in the last words of a room; what is kept stays as typed, and so does an address. One to three emoji alone stand larger. The writing
box has the button of the module [smileys](../smileys/README.md) where the application includes it; without it only what is shown changes.

**Names after an @** (`mentions`): a member's name typed whole is marked in the message, a little more for whose it is, 5 in one message at most, and they are told by the bell, once by one message, at most 10 by one corrected over and over. The
names on the page are offered as one types. They are found by whoever answers `people.named`: the forum module does, with its own setting on or off; where nobody answers, nothing is marked. The name of one who may not read the room stays as typed;
one who blocked the writer is told nothing, and the writer learns nothing of that. Names are looked for at each showing, by what was found a moment ago; whoever is told of a message is looked for anew (`fresh`), so that a name which passed to another member
tells the one who has it now. A name taken out by a correction leaves the bell; put back, it is there again, and nobody is told a second time.

**Somebody's first words** (`first_days`): the first message a member writes in the rooms has a mark beside it for so many days, for whoever reads the room. Which one it is is kept from the moment the setting is on. It is reckoned from the messages
still kept: one who comes back after all of theirs were deleted is new again.

**Answers, signs, corrections.** What the chat's settings let be done with a message is done in the rooms too: `replies`, `signs` (with `first_signs`),
`edit_minutes`, `delete_own`. With all of them off a room's page, its JSON and what is sent live are as without them.

- A tap on a message, the pointer or the keyboard's focus opens a row over it: the signs, *Correct* for one's own, *Answer*, and *More*, the
  message's menu. The words answered or corrected stand in a strip over the writing box; Escape or its cross gives them up, with what one was
  writing before. The last message of somebody else has an arrow, so that one learns of it.
- Without scripts all of it is on the message's own page, `/<route>/<slug>/m/<id>`; `?answer=<id>` opens the room with the strip filled,
  `?around=<id>#m-<id>` opens it at a message, however old: the link one copies from the menu, and where a quote leads. Who put which sign:
  `/<route>/<slug>/m/<id>/signs`, for members alone.
- Each page is told a line as its reader sees it: one said by somebody they blocked is quoted without its words, their signs are neither
  counted nor named. Another worker is sent the facts and makes the lines for its own readers.
- One who may only read a room, or was kept from writing, signs and answers nothing there. They may still take back a sign, and delete what is theirs.

**In groups, by days**: with the setting `grouped`, what one member writes within five minutes stands under one head, and a line over each day says
*Today*, *Yesterday* or *Thursday, 24 December*, by the chat's `timezone`. Every line keeps its whole head in the page, for screen readers.

**For a script of your own.** `/<route>/<slug>/lines` (`Accept: application/json`; `?before=<id>` for older ones) gives `{lines, older}`. Where something of the
above is on, a line has besides `mine`, `edited`, `quote` (`null`, or `{id, state}`; `state` is `there`, `blocked` or `gone`, and of one that is there also `name, text, edited, mine, ink, v`),
`signs` (`[{sign, n, mine}]`), `may` (`{reply, signs, edit_until, delete}`), `v` (greater after each change of its words or signs) and `key` (another whenever anything of it is shown otherwise to
this reader); where they are grouped, also `day`. With `smileys` a line of nothing but emoji has `alone`; with `smileys` or `mentions`, one's own that may still be corrected has `typed`, its text as sent, where it is shown otherwise; a piece of the text (`parts`) that is a name has `named` (`me` or `other`);
with `first_days` a line has `first`; where the writer has a page, `page`. The acts are POSTs to `/<route>/<slug>/m/<id>`: `do=sign` with `sign` and `on` (`1` only puts it, `0` only takes it back; without it, the one or the other), `do=edit` with `body`,
`do=delete`; the answer is `{id, done, line}`, or `{error, code}` with 400. A message is sent as before, with `reply_to`. Live: `said` and `changed` bring a line, `gone` a list of numbers, `again` asks for the lines anew.

**The bell.** The hub draws none, but answers the one of the application (`bell.rows`, `bell.count`, `bell.seen`: [their shapes](../meetings/README.md#the-bell)) with what somebody is told of from the rooms: an answer to what they wrote
(`hub.answer`), their name in a message (`hub.name`, with `mentions`), and one quiet line for all the signs since they last looked (`hub.signs`). One row a message, never for what one wrote oneself or by somebody one blocked. Only which
message it is is kept, for 30 days: the words are read at each showing, so what is hidden or deleted, or in a room they no longer read, is not there and not counted. The open pages of whoever is told hear the event `bell`; `hub.js` passes it on as the page's own
event `nest:bell`, at which the application may look again at its number.

**Several workers** (`nest serve`) tell each other through `nest.pubsub`: bind it to redis. Without it each worker knows its
own pages: a message is live, a hidden one goes and a member is "here" only for the pages the same worker holds; the
others see it right when they next load the room. One worker needs nothing.

**What is kept.** The messages, `keep_days` (90), deleted by the day whether or not anyone writes; the marks. When an account goes
(`account.forget`) so do its messages here and its marks; the copy of its data (`account.export`) has how far it read in the rooms it may read then, and names no other; its blocks are the chat's, which answers too. When it is made one with another (`account.join`), what either had
read is read.

## For the application

```python
from nest_hub import day_said, erase, first_words, latest

latest(request)          # the last line of each room the reader may read, newest first: slug, title, space, called, colour, href, closed, name, time, text
erase(request, user.id)  # all a member wrote in the rooms and the signs they put there, gone from the open pages too
first_words(request)     # members' first messages of the last 7 days that nobody answered, in the rooms this reader looks after: slug, title, called, colour, href, name, at, text
day_said(request, at)    # a day (at: a moment in UTC) as a closed room says it: "26 March"
```

- `host.lookup("hub.latest", request)`: the same without importing. `called` is the name to show: with the space's before it where the space is apart.
- Answer `hub.card` (`{"url", "room"}`: a web address found in a message, and the room it is in) with `{title, note, colour}` and
  the message shows it as a card. Everyone who reads the room sees it: say nothing of what some of them may not read. Answer only for addresses of your own, from memory: it is asked whenever the message is shown. The hub fetches nothing.
- With the `avatars` module (or another that answers `people.icons`) a member's icon stands beside what they said and among who is here,
  for visitors too in the rooms they may read. Without it, the letter of their name on a colour.
- Answer `people.page` (an account's number → the path of their page, on this site) and a member's name leads there, beside what they said, among who is here and who signed. `hub.js` asks that page for its block `card`
  (`X-Nest-Embed: card`) and shows it over the room; a page without one is opened. Visitors are not led there.
- Visitors see no marks. Answer `people.marks` (a list of account numbers) with `{number: [{text, colour}]}` and small marks stand beside those members'
  names: `text` (a string, or one for each language) is read by screen readers and shown under the pointer, `colour` is a name as a
  room's. It is asked once for a page, and once for a live message; the forum asks the same.
- Restyle: the theme's tokens, `--hub-around` (the height the page needs above and below the hub), the classes `hub-*`.
  An application's `hub/_more.html` stands under the list of rooms, its `hub/_top.html` last at the head of a room (it knows `room` and `people`), its `hub/_beginning.html` after the last message.
  The markup of one message is in `hub/_line.html`; the script fills the same one.
- What an application may give a look of its own where messages are answered and signed: `hub-quote` (`-mine`, `-gone`, `-blocked`), `hub-quote-words`, `hub-signs`, `hub-sign` (`-mine`, `-pic`, `-n`), `hub-signers`,
  `hub-edited`, `hub-acts` and `hub-act` (on `hub-line.hub-open`), `hub-reply`, `hub-answering` (`-mine`; with `hub-correcting`), `hub-found`; the menu: `hub-message`, `hub-signs-all`, `hub-doings`, `hub-doing`,
  `hub-apart`; the pinned line: `hub-pinned`, `hub-pin`; the list with its last words: `hub-lasts` (alone on its page: `hub-list-alone`), `hub-rooms-top`, `hub-rooms-title`, `hub-alive`, `hub-when`, `hub-last`, `hub-unread`, `hub-count`, `hub-quiet`, each room's link with
  its `data-room`; who signed: `hub-who-signed`, `hub-signed`; the days and groups: `hub-day`, `hub-follows`, `hub-followed`; `hub-named` (`-me`), `hub-names` (those offered), `hub-first`, `hub-beginning` (`hub-begun`: the one chosen), `hub-mending` (a correction on its way),
  `smileys-only`; a member's card: `hub-dialog.hub-person`, `hub-back-to` (its way out). A line, a quote and the strip carry `data-ink`, the colour of their writer's icon: `[data-ink="#5b3f9b"] { --hub-ink: #5b3f9b }` colours the quote by who is quoted.
