<!-- nest:readme -->
# Messages

Private conversations between members, with read state and live delivery.

**Version 0.12.0** · module · works with Nest `>=0.5.8,<1` · licence MIT

| | |
|---|---|
| package | `nest-messages` |
| name in a manifest | `messages` |
| category | community |
| reference | https://nest-framework.org/docs/reference/modules/messages |

## Using it

In an application's `module.yml`:

```yaml
modules:
  - name: messages
    route: /messages
```

## Settings

| setting | kind | default |
|---|---|---|
| `max_recipients` | int | `10` |
| `per_hour` | int | `60` |
| `pairs` | bool | `False` |
| `replies` | bool | `False` |
| `grouped` | bool | `False` |
| `smileys` | bool | `False` |
| `who_default` | str | `anyone` |
| `new_per_day` | int | `0` |
| `reports_days` | int | `30` |

What each does: the reference page, or the admin panel's Settings.
<!-- /nest:readme -->
An application may bar a member from writing (a game: a character who cannot read) by answering
`messages.may_write` with the reason to show, or nothing to let them write.

**Dispatches.** An application sends one letter to many, one way, with `send_dispatch(nest, kind,
sender, recipients, subject, body, seal=…, audience=…, scope=…, sender_name=…, reply_to=…)`
(recipients: account ids, or {account: seconds on the road}). It is written once, with a copy for
each recipient, and shows in its kind's folder (`official`, `admin`, or the application's own,
named in its locale as `messages::<kind>`) with a seal drawn from its kind. A member's own letter
never shows that way. Blocks don't hold a dispatch back. A recipient may answer whoever
`reply_to` names, from the server's record. `send_letter(nest, sender, recipients, subject, body)`
sends a letter in a member's name, as the page would (a game's scribe). `GET <route>/unread` gives
the unread count as JSON.

**The audit log.** A reported letter hidden or kept is in auth's audit log, under its writer's account; the text of a
hidden one goes from the log with that account.

**Two accounts made one.** The module answers `account.join`: letters, dispatches, groups, blocks and reports go on with the account that
stays, under its name. A conversation between the two alone is deleted.

## Conversations of two

With the setting `pairs` (off by default; the server is started again) the module is another thing, for a site whose members
talk to each other and nothing more. Choose it from the start: conversations begun before are not shown, and official letters
and groups are not for it (`send_letter` and `send_dispatch` refuse).

- **One conversation for each two members**, whoever begins, at `<route>/with/<account>`. It is begun from a member's name (the
  hub's and the forum's pages link to it by themselves) or by a name written whole; never by an email address.
- **A copy for each.** Who deletes theirs does not touch the other's; what is in nobody's copy is gone from the database. When an account
  goes (`account.forget`) so do its copies, and the other's stays under *deleted account*. What was written in the very moment it went is
  found and treated alike within hours.
- **A member's copy of their data** (`account.export`): their own copies, with what the other wrote to them there, and their choices.
- **Two accounts made one** (`account.join`): the conversations of both go on with the one that stays. Two with the same member become one,
  in the order it was written; what either of the two had deleted from their copy does not come back, and nothing unread is taken for
  read. What the two accounts wrote to each other is deleted. All blocks stay, and the narrower of the two choices.
- **Whom one lets write**: anyone, those one has something in common with, nobody (`who_default` until they choose), and blocks. One already
  written to may answer. One refused reads the same words, whatever the reason.
- **Shown to the moderators**: one message, and of the five before and the five after only those the one who reports it ticks. A copy of those is
  what the moderators see (`messages.judge`, for the whole site), until `reports_days` after they judged it; one's own case is not
  shown to a moderator it concerns, nor, where auth goes by rank (`judge_by_rank`), one of somebody above them; the administrators then see all. A hidden message is shown to neither of the two, nor can it be reported again or added to a report. No page, search, audit entry, log or live message holds any other text.
- **Live**: `messages.user.<id>` says only that there is something new with someone. The page then asks for it. It closes within a minute
  after its sign-in ended. `<route>/unread` gives the count for the site's menu.

### Answers to a message

With `replies` as well (off by default; it applies at once), a message may answer another of the same conversation:

- **What is kept** is the number of the message answered, `messages_message.reply_to`. The line over an answer (whose it was, its first 90
  signs, no emoji cut in two) is made at each showing from the reader's own copy, so nothing deleted or hidden comes back through it: one deleted from that copy,
  or hidden by a moderator, says only *This message is not here any more*. An answer to what is not in the writer's copy is refused, the words kept.
- **Without scripts** `<route>/with/<account>?answer=<message>` shows the line above the writing box, which sends `reply_to`;
  `?around=<message>` is the page a message is on. With `talk.js` one answers without leaving the page, and on a phone the writing box keeps the focus.
- **One message deleted** from one's own copy, from the ⋯ beside it (`POST <route>/with/<account>/delete/<message>`): the other keeps theirs. One's other
  open pages are told its number alone.
- A report shows the moderators the message, not what it answered, unless the one who reports ticks that too. In the copy of one's data an answer
  has `answers`: when what it answered was written, or nothing if that is not in one's copy.

An application may give the line the colours of the two: `--talk-theirs` and `--talk-own`. Its parts: `talk-quote` (`talk-quote-mine`, `talk-quote-gone`) over an
answer, `talk-answering` (`talk-answering-mine`, `-to`, `-words`, `-off`) over the box, `talk-tools` with `talk-answer` and `talk-more` beside each
message, `talk-latest` on the last one of the other's, whose *Answer* is said in words.

### In groups, by days

With `grouped` (off by default; it applies at once, with `replies` or without) what one writes within 5 minutes of their last, with nothing between, stands under
one name and hour, and a line stands over each day: *Today*, *Yesterday*, *Thursday, 24 December* (the year when it is another), then hours alone. Days and hours are in the site's
time zone, the same from the server and in what comes live. It is a setting of its own because it changes how every conversation looks, not what may be done in one.

**Each line keeps its whole head in the page.** Whether it is seen comes from the line before it, so one that goes away in the middle takes no head with it. `grouping.py` says it of a
whole page and `group()` in `talk.js` of what comes and goes; they are changed together (`tests/test_messages_grouped_page.py` holds both to the same).

The classes, for an application's own look:

| class | on |
|---|---|
| `talk-grouped` | the conversation (`section.talk`), with the setting on |
| `talk-day` | the line over a day, its words in a `span` |
| `talk-new` | the line "new messages", its words in a `span` |
| `talk-line`, `talk-mine` | a message; one's own |
| `talk-follows` | a message under the head of the one before it |
| `talk-followed` | a message with another under its head: the last of a group, or one alone, has it not |
| `talk-latest` | the last of the other's (with `replies`) |
| `talk-who` | the head: `b` the name, `time` the hour, then `talk-tools` or `talk-report` |
| `talk-quote`, `talk-body` | what it answers; its words (`smileys-only`: one to three emoji alone) |
| `talk-tools`, `talk-answer`, `talk-more` | the arrow and the ⋯; `talk-answer-said`: *Answer* in the menu |

The colours and shapes are the theme's until an application sets these on `.talk`:

| variable | what | until set |
|---|---|---|
| `--talk-bubble`, `--talk-bubble-line`, `--talk-bubble-text` | the other's: ground, border, words | `--surface`, `--border`, as around |
| `--talk-own-bubble`, `--talk-own-bubble-line`, `--talk-own-bubble-text` | one's own | `--surface`, `--accent`, as around |
| `--talk-round`, `--talk-round-joined` | the corners; those between two of a group | `--radius`, a third of it |
| `--talk-gap`, `--talk-gap-joined` | the space over a group; between two of one | `.6rem`, `.2rem` |
| `--talk-day`, `--talk-day-text` | the line over a day | none, `--muted` |
| `--talk-theirs`, `--talk-own`, `--talk-quoted` | the line over an answer: the two's colours, its ground | `--accent`, `--muted`, `--bg` |

Without names (the sides say whose each is; they are still read aloud), and with the hour after the last words of a group, or under them where there is no room:

```css
.talk-grouped .talk-line { display: flex; flex-wrap: wrap; justify-content: flex-end; }
.talk-grouped .talk-body { margin-right: auto; }
.talk-grouped .talk-who > time { order: 1; }
.talk-grouped .talk-who > :is(.talk-tools, .talk-report) { order: 2; margin-left: -.4rem; }
.talk-grouped .talk-follows:not(.talk-followed) .talk-who > time { position: static; width: auto; height: auto; clip-path: none; }
.talk-grouped .talk-who > b, .talk-grouped .talk-followed .talk-who > time { position: absolute; width: 1px; height: 1px; overflow: hidden; clip-path: inset(50%); white-space: nowrap; }
.talk-grouped .talk-quote { width: 0; min-width: 100%; }
.talk-grouped .talk-line:has(> .talk-quote) { min-width: min(17rem, 100% - 3.1rem); }
```

### Typed faces as emoji

With `smileys` (off by default; it applies at once) a typed `:)` is shown as 🙂 in the conversation, over an answer, in the list's last words and on the page of a report, in what was written
before too. What is kept stays as it was sent, and so the moderators and the copy of one's data have it. Where the application includes the module `smileys`, the writing boxes turn faces as one
writes and have its button, and a message of one to three emoji alone is larger (`smileys-only`).

### The words

An application rewords any text of this module alone in its own catalog, as `"messages::<the English>": "…"`. In Romanian the pages of conversations of two say *Raportează* for reporting. What they
share with the letters keeps the letters' words: `messages::Reported` and `messages::Judged` (the tabs of the moderators' page), `messages::Reported message hidden`, `messages::Reported message kept` (the audit
log), `messages::Reported messages: hide or keep` (the right).

It is not sealed end to end: whoever has the database can read it. Say so on the site's privacy page.

What the application may answer:

| lookup | asked with | answer |
|---|---|---|
| `messages.circle` | `{user, other}` | `True`: the two have something in common (without an answer `circle` is not offered) |
| `messages.may_start` | an account | why it may not begin a conversation now (a string, or one for each language), or nothing |
| `messages.blocked` | `{user_id, other_id, on}` | nothing: it is told that one blocked another, or took it back |

Another module asks `people.write` with an account's number for the address where one writes to it. An application's
`messages/_report_more.html` stands under a judged message in the admin panel (`r`, the report).
