<!-- nest:readme -->
# Messages

Private conversations between members, with read state and live delivery.

**Version 0.11.0** · module · works with Nest `>=0.5,<1` · licence MIT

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
  signs) is made at each showing from the reader's own copy, so nothing deleted or hidden comes back through it: one deleted from that copy,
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

It is not sealed end to end: whoever has the database can read it. Say so on the site's privacy page.

What the application may answer:

| lookup | asked with | answer |
|---|---|---|
| `messages.circle` | `{user, other}` | `True`: the two have something in common (without an answer `circle` is not offered) |
| `messages.may_start` | an account | why it may not begin a conversation now (a string, or one for each language), or nothing |
| `messages.blocked` | `{user_id, other_id, on}` | nothing: it is told that one blocked another, or took it back |

Another module asks `people.write` with an account's number for the address where one writes to it. An application's
`messages/_report_more.html` stands under a judged message in the admin panel (`r`, the report).
