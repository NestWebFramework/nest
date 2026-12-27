<!-- nest:readme -->
# Chat

Live chat rooms and talks between two, with their history and moderation.

**Version 0.6.1** · module · works with Nest `>=0.5.6,<1` · licence MIT

| | |
|---|---|
| package | `nest-chat` |
| name in a manifest | `chat` |
| category | community |
| reference | https://nest-framework.org/docs/reference/modules/chat |

## Using it

In an application's `module.yml`:

```yaml
modules:
  - name: chat
    route: /chat
```

## Settings

| setting | kind | default |
|---|---|---|
| `max_length` | int | `500` |
| `per_minute` | int | `12` |
| `keep_days` | int | `7` |
| `history` | int | `50` |
| `mute_hours` | str | `1,24,168` |
| `timezone` | str | `UTC` |
| `replies` | bool | `False` |
| `signs` | str |  |
| `first_signs` | str |  |
| `signs_per_minute` | int | `30` |
| `edit_minutes` | int | `0` |
| `delete_own` | bool | `False` |
| `tell_blocked` | bool | `False` |

What each does: the reference page, or the admin panel's Settings.
<!-- /nest:readme -->
## How it works

Live chat for any Nest application: **rooms** (many people) and **talks** between two, with
their history, read marks, blocking and reports for the moderators.

A room is a key (`site.room.lobby`, `site.talk.u3.u7`). The module stores and moderates the
messages; who may read and write a room, and under what name, is the application's: it
registers a **policy** for its keys' prefix (`nest_chat.register("mygame.", policy)`), or uses
the service from its own routes (a game with its own gate does that, and delivers the
messages on its own live topics).

**Blocks.** `POST /<route>/block` with `{"speaker": "u7"}` (`"on": false` takes it back): the member no
longer reads that speaker, and a talk's new messages are not sent live to them. An application that
delivers messages itself asks `service.blocked_by(db, speaker, accounts)` (those to leave out, on their
devices too), and passes the reader to `service.talks(db, speakers, user_id=...)`. A shared room's live
message goes to all: the page leaves out the reader's `blocked` (in the room's `messages` answer, or
`service.blocked(db, account)`).

The site's own rooms (`site.`) are for signed-in members: `GET /<route>/site.room.lobby` shows a
room with a form; new messages arrive live (`chat.room.<key>`).

Settings: `max_length` (characters a message), `per_minute` (messages a member may send),
`keep_days` (a room's history; talks between two are kept), `history` (messages shown).

**A timed mute.** A moderator keeps a member from writing for one of `mute_hours` (hours:
1, 24, 168 by default) from the admin panel's *Chat* page (a reported message's writer; the
mutes holding now, each to lift) or from a message's menu (`POST /<route>/mute/<message id>`
with `{"hours": N}`, `POST /<route>/unmute/<account id>`; role moderator), never of an account
holding a role the moderator does not (an administrator's). The mute is kept
in `service.say` itself, so an application's own routes refuse a muted member too: a
`ChatError` with code `muted` and `until` (in `timezone`, "12.12.2026 18:00") and `until_iso`
(UTC) for its own words. A new mute replaces an older one; an ended one is forgotten.
With `scope=` (a word of the application's: "club:chess") `mute`, `unmute` and `muted_until` are of a mute that holds in one
part of the site alone; `say` does not ask of those, whoever writes there does (the hub, for its rooms).

**Answers, signs, one's own corrected or deleted.** All off by default: `replies`, `signs` ("like thanks laugh bravo wonder"; `first_signs`:
those for the first message somebody writes in the rooms; `signs_per_minute`), `edit_minutes`, `delete_own`. With any of them on, the module's room has
beside each message a link to its own page (`GET /<route>/<room>/m/<number>`), where all of it is plain forms; `POST` there takes `do`: `sign`
(`sign`; `on`: 1 only puts it, 0 only takes it back, neither: the same again takes it back), `edit` (`body`), `delete`, `report` (`reason`), `block`; a script
gets `{id, done, line}`. `GET …/signs` says who put which, to members who may read the room. `GET /<route>/<room>/messages` then has the lines as
`view` gives them, and `?around=<number>` the room opened there. What is told live (`changed` `{room, ids, what}`, `gone` `{room, ids}`) has no word of a
message in it: the page asks again.

- An answer points at a message of the same room (`service.say(..., reply_to=)`) and keeps no copy of it: what it quotes is read at each showing. Deleted,
  hidden or past its days, it is `gone`, whichever; its writer blocked by the reader, `blocked`.
- One sign for each member under a message, never one's own; numbers and names leave out whom the reader blocked.
- A correction keeps the first wording, for whoever judges a report, and nobody else. A message deleted by its writer leaves a row without words until the
  room's days are over: on SQLite its number would go to the next message.
- A report keeps the words it was made about until it is judged, 30 days at most; then the report of a deleted message goes too. Corrected after it was reported, a message may be reported again by the same member, also after a moderator kept it. A form that
  judges sends `wording` along (`service.wording(m)`, as the page had it): a message corrected meanwhile is shown again before anything is decided.
- When an account's words are erased (`service.erase`), the last message ever sent leaves an empty row, whoever wrote it: its number is not given again.
- A muted member answers, signs and corrects nothing; they may delete what is theirs, and take a sign back.

For an application or module with pages of its own (the hub), `nest_chat.acts` has `sign`, `edit` and `delete_own`; `nest_chat.view` has `lines` (a page for its
reader, in the same few queries however long it is), `facts` and `seen_by` (one message told to many open pages), `around` and `signers`. After an act:
`tell_changed(request, room, ids, "edit" | "signs")` or `tell_gone(request, room, ids)`; who shows the rooms answers `chat.changed` and `chat.gone`. A line's `v` grows with
each change of its words or signs, and its quote has the `v` of the message quoted.

**Rooms on another module's pages** (the hub's). The module may be included without a route: then it has no
pages of its own. A policy may also say how many days its rooms keep their messages (`keep_days(request, room)`), and whether a moderator
sees a room's reported messages (`judges(request, room)`; not said, everyone who holds `chat.moderate`).
Whoever shows the rooms answers `chat.said` (a message, just written), `chat.judged` (`{id, room, hidden}`) and
`chat.blocked` (`{user_id, speaker, on}`), and after its own `service.say` or `service.block` gathers the same.
The chat answers `account.join`: of two accounts made one, what was said, the blocks by and of either, the reports and the longer
of two mutes go on with the one that stays, and what was said is shown under its name.
With the setting `tell_blocked` (off by default, read at the start) it answers `people.blocked` too (an account's number → the numbers of the accounts it blocked): whoever one blocks in the chat is then also blocked in the modules
that ask, as the forum and the meetings do. An application that answers it itself has `service.accounts_blocked(db, account)`. Only the site's own speakers (`u7`) are accounts; one under a name of the application's own (`game.c12`) is not told.
It answers `account.forget` (the messages stay, under a deleted account; its blocks, its mutes and the reports it sent go) and `account.export`.
Once a day the mutes that ended go too, with their reasons.
The service gives them `message`, `unread`, `lasts` (the last message of each room, for a reader), `first_unanswered` (members' first messages nobody answered), `tidy`, `erase`, `unsign` (the signs an account put in the rooms with one prefix) and `forget`; `judge_message` and `mute_author` are the
moderators' acts, with the audit log.

`service.around(db, message, each)` gives what was said just before and after a message, for the one who judges it. An application that
answers `reports.open` has a page of its own for the reports; the panel's *Chat* page then counts nothing twice.

**The audit log.** What the moderators do is in auth's audit log: a message hidden or kept, a writer muted or let
write again, with the account it concerns. On a site that asks reasons (`audit_reasons`) the JSON routes want one too:
`{"hours": N, "reason": "…"}`, `{"reason": "…"}`; without it, 400.
