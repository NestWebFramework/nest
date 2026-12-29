<!-- nest:readme -->
# Forum

Boards, topics and posts with moderation, editing, and replies that arrive live.

**Version 0.17.0** · module · works with Nest `>=0.5.8,<1` · licence MIT

| | |
|---|---|
| package | `nest-forum` |
| name in a manifest | `forum` |
| category | community |
| reference | https://nest-framework.org/docs/reference/modules/forum |

## Using it

In an application's `module.yml`:

```yaml
modules:
  - name: forum
    route: /forum
```

## Settings

| setting | kind | default |
|---|---|---|
| `public_read` | bool | `True` |
| `edit_minutes` | int | `30` |
| `posts_per_page` | int | `30` |
| `topics_per_page` | int | `30` |
| `posts_per_minute` | int | `5` |
| `pictures` | bool | `False` |
| `avatars` | bool | `True` |
| `avatar_tries` | int | `10` |
| `picture_types` | str | `jpeg,png,webp` |
| `picture_mb` | int | `2` |
| `picture_px` | int | `1280` |
| `pictures_per_post` | int | `2` |
| `pictures_member_mb` | int | `10` |
| `pictures_total_mb` | int | `300` |
| `mail_language` | str | `ro` |
| `moved` | str | `no` |
| `moved_to` | str |  |
| `moved_title` | str |  |
| `answers` | bool | `False` |
| `smileys` | bool | `False` |
| `mentions` | bool | `False` |
| `signs` | str |  |
| `signs_per_minute` | int | `20` |
| `mute_hours` | str | `1,24,168` |
| `staff_mark` | bool | `False` |
| `public_names` | str | `known_as` |

What each does: the reference page, or the admin panel's Settings.
<!-- /nest:readme -->
**Groups.** The application may write groups for its boards in its own `module.yml`; the index then shows the boards under
their group's name and colour, those in no group first, and a board's and a topic's pages say which group they are in:

```yaml
forum:
  groups:
    - {key: club, title: {ro: Clubul, en: The club}, colour: blue}
```

`title` is a string, translated by the application's catalogs, or one for each language; `colour` a name: `slate` (the default),
`blue`, `green`, `orange`, `red`, `purple`, `teal`, `brown`, or one the application's stylesheet gives (`.forum-c-<name> { --forum-c: ... }`).
A first-level board is put in a group on its page in the admin panel, or by the application; the boards in it follow. The pages
`forum/board.html`, `forum/new.html` and `forum/topic.html`, and so the layout, have `group` (`key`, `title`, `colour`, `url`, or none).
`url` (`/club/forum/`, none by default) is a page of the application's own with that group's boards: the way back from its boards and
topics then leads there, under the group's title, and not to the forum's index.

**Boards the application needs.** Answer `forum.kept` (a board's slug) with whether it is one your pages count on: the admin panel then
offers neither its archive nor its deletion, and refuses both by any road. Once you answer, the group of every board is yours to set
(`service.update_board(group=...)`): the panel no longer asks for it.

```python
from nest_forum import service

service.ensure_board(db, "Ideas", slug="club-ideas", group="club", support=True)
service.ensure_board(db, "Problems", slug="club-problems", group="club", statuses="seen,fixed", notice="What is wrong, and where?")
service.boards(db, group="club")            # that group's boards, as the index has them
service.latest_topics(db, 5, group="club")  # the topics with the newest replies in them
```

What `ensure_board` is given, it sets each time it is called; what it is not given stays as the team left it.

**Statuses** (`statuses`, separated by commas; none by default) are the marks a board's topics may be given by its moderators (those with the right `forum.status`, a moderator's by default):
shown in the lists and on the topic, each a filter of its board, every change in the audit log. **A notice** (`notice`) is a line above
the form for a new topic. Both are translated by the application's catalogs, when these have them.

**Supporters** (`support`, off by default): a member supports a topic of such a board, once, never their own, and may take it
back. They are the thanks to the opening post, asked for by the topic's title instead of under the post. The board can be
ordered by them; a closed topic's stay as they were; a topic merged into another brings its own along.

**Answers beside the posts** (`answers`, off by default). *Answer* stands under every post and at the top: the box opens where one reads, at the
bottom of the window, with the post's name and first words over it, and the words selected in the post, if any. Without scripts it is a link
(`?answer=<post>`). The server writes the quote as the answer is sent, in a form of its own at the start of the text:

```
> Name (/forum/p/12):
> the words
```

Shown as a quote with its link; whoever is quoted is told. Only that form is understood, and only for a post of the same topic; the rest of a text stays as typed. Anybody may type that form,
so it is shown as a quote only where the post has those words, or had them since the answer was written: else it stands as the text it was typed as. So it does in the reports and in a post's earlier versions, always. A quote
of a post hidden or deleted since says *This post is no longer here*, one of somebody the reader blocked says so, neither with the words. With the `editor` module the quote is its HTML, as before.
The setting also puts the report and the moderators' acts in a menu (⋯) beside the date, tells whom a post's own writer names by an edit, once, and lets
a post that comes live be asked for by each page (`<forum>/p/<id>/shown`), so that it has the buttons of whoever reads it: the event itself carries no words any more.
Where the page has something fixed at its foot, the application's stylesheet says how high: `--forum-bottom`.

**Signs** (`signs`, empty by default: the thanks, as they were). The names of those offered, of `like thanks laugh bravo wonder`; there is none against. One a member
under a post, another replaces it, the same again takes it back; `signs_per_minute` at most. None under one's own post, one hidden, or by a member kept from
writing (who may still take theirs back); under somebody's first post only `like`, `thanks` and `bravo`. Everyone who reads the topic sees how many; whose they are, only members (`<forum>/p/<id>/signs`). Nobody's total is
shown. The thanks given before there were signs stay a number, without names, for good: nobody who gave them knew that they would be shown; so does the support of a topic, whose opening post has no signs.
The drawings are the macro `sign` of `forum/_signs.html`: `{{ sign() }}` once in a page, then `{{ sign("like") }}`.

**Emoji** (`smileys`, off by default). A typed `:)` is shown as an emoji in the posts, those written before too, in the words quoted, over the box, in the search and in the bell. What is kept
stays as it was typed, and so do the titles, the names, links and code. A post of one to three emoji and nothing else has the class `smileys-only` around it. Where the application includes the module `smileys`, the
writing boxes have its button (not the editor's box).

**Names** (`mentions`, off by default). A member's name typed whole after an @ is marked in the posts, as text, with the class `forum-named`, and `forum-named-me` for whoever reads their own. The longest name that somebody has
counts, up to where a word ends; one that two members have is nobody's. At most 5 members in one post, and 10 told by one post however often it is edited. Somebody who may not read the board is not told, and their name stays as it was typed;
somebody who blocked the writer is not told either, and the writer sees no difference. With the setting off whoever is named is told, as before, and nothing is marked.

Another module finds names in its own texts by asking `people.named`, whatever the setting:

```python
found = (nest.lookup("people.named", {"texts": ["Bună, @Ana Maria!", "nobody"], "most": 5}) or [])
# [[{"start": 6, "end": 16, "id": 7}], []]: of each text, in order, where its names stand (characters, the @ with them) and whose they are
```

`texts` are plain, as they were typed; ask for all those of a page at once. What was found is kept for ten minutes, so a page seen again asks the database nothing; `"fresh": True` asks anew, for a text
that is being written. `most` (5 when not said) counts different members; one named again is found again. `"accounts": False` looks only
among the names the application knows its people by (`people.find`), for a place that must not tell whose account a name is. Whoever asks looks at the rest: who may read the place, who blocked whom, who is told; and marks the text
itself, escaping its pieces.

**The bell.** The forum answers `bell.rows`, `bell.count` and `bell.seen` (their shapes: the README of `meetings`) from its notices: `forum.reply`, `forum.topic` (a new topic on a board one follows), `forum.quote`, `forum.mention`, `forum.step`. The rows are made at
each showing, for whoever reads: one whose post is hidden or gone, of somebody they blocked, or on a board they may not read now is not there and is not counted; the words are read from the post and are not kept. Seen in the bell is
seen on `<forum>/notices`, and the other way round; with `answers` on, the number in the forum's own bar and the daily mail leave out the same ones. With `signs` on there is one quiet row more, `forum.signs`: how many signs were put yesterday (by the site's clock)
under what one wrote, never counted; for it the forum keeps when a sign was put. The rows stay as long as the notices do, the last 200.

**The classes of a post** (with `answers`), for an application that draws the posts its own way. The forum's own stylesheet draws nothing with those marked *.

| class | on |
|---|---|
| `forum-p` | a post (`li`), beside `post`; its edges and bands may be its `::before` and `::after`, which the forum does not use |
| `forum-tone-0` … `forum-tone-7` * | a post, a quote (`forum-q`) and the strip (`forum-answering`): whose it is, of the writer, of the one quoted, of the one answered. The same number as in the hub's rooms where the accounts' own names are shown; elsewhere made of the name |
| `data-ink="#5b3f9b"` * | on the same three, the colour of that member's icon, where they show one: `.forum-p[data-ink="#5b3f9b"] { --forum-ink: #5b3f9b }` |
| `--forum-ink` * | a variable set by `forum-tone-N` |
| `forum-p-first` * | the post that opened the topic; in it `forum-opened`, the words *opened the topic*, not shown until the application does (`display: inline`) |
| `forum-p-mine` * | one's own |
| `forum-p-asked` * | the post being answered, while the box is open for it |
| `post-meta`, `post-who`, `post-author`, `forum-when`, `forum-corrected`, `post-n` | the head: the name and its marks, the date, *corrected*, the number |
| `forum-more`, `forum-menu` | ⋯ and what it opens (in the head; `position: absolute` puts it elsewhere) |
| `post-body`; `forum-q`, `forum-q-who`, `forum-q-words`, `forum-q-gone` | the words; a quote, whose, its words, one without words |
| `forum-named`, `forum-named-me`, `smileys-only` | a name; the reader's own; nothing but emoji |
| `forum-foot`, `forum-do`, `forum-answer`, `forum-correct` | under the words: the signs, then *Answer* and *Correct* |
| `forum-signs`, `forum-sign`, `on`, `forum-sign-add`, `forum-sign-all`, `forum-who` | the signs, one, one's own, the way to the others, whose they are |
| `forum-blocked` | a post folded, of somebody blocked |
| `forum-reply`, `forum-near` | the form; while it stays at the foot of the window |
| `forum-answering`, `forum-answering-who`, `forum-answering-words`, `forum-answering-off` | the strip over the box: for whom, their first words, the way out |
| `forum-place` * | the line under the box that says who reads |

**Whom one blocked.** The forum has no such list of its own: it asks `people.blocked` (an account's number → the accounts it blocked; all the answers are counted together). Their posts are folded, *A post from
someone you blocked*, with a press to see them; their naming, quoting and answering tell nothing; under a post they are neither counted nor named to whom blocked them. They are never told.
Without an answer nothing changes.

**Marks beside names.** Answer `people.marks` (a list of account numbers) with `{number: [{text, colour}]}`: `text` (a string, or one for
each language) is read by screen readers and shown under the pointer. Asked once for a page; never on a private board, which
shows characters and does not say whose. The hub asks the same.

**Icons.** With the `avatars` module (or another that answers `people.icons`) a member's icon stands by their posts and on their profile,
where they uploaded no picture. Only with `public_names: account`, and never on a private board: it is the account's.

**Who reads each board, said by the application.** One that answers `place.access` (see
[lookups](../../docs/develop/lookups.md#who-may-read-a-place)) decides for every road to a public board and the boards in it: a board one
may not read is nowhere (its address, the index, the latest, the search and its count, new posts, notices and the mail, profiles, live
replies, the JSON addresses). Who reads a board stands beside its name and where one writes. Visitors see the names, and the icons: no profile, picture or
mark. Those who judge a place hide and mute there and see its reports; where the place is a part of the site (`scope`), their mutes
hold there alone. A topic is not moved or merged where more people would read it (`place.wider`). When what a member may read
changes, `gather("place.changed", user_id)` closes their open topics at once (on the other workers, within the minute).

Where the application has a page of its own for all reports, it answers `reports.open`, and the forum's link leads there; it hides,
keeps and stops by the forum's own acts:

```python
from nest_forum import judging

judging.judge_post(request, db, post, user, True, "why")               # hide (False: show again; None: keep, the reports closed)
judging.stop_member(request, db, user, uid, 24, "why", scope="club:chess")
```

`place.team` says whom the mark of the team stands beside. An application's `forum/_notices_more.html` stands over a member's notices.

**Polls.** *Poll* stands beside *New topic*: a question, 2 to 8 choices, a last day if one likes (or a poll with any topic). One vote a
member, changed until it ends; everyone who reads the topic sees the counts; none from a member kept from writing. The lists
mark the topics with a poll. For a page of the application's own:

```python
from nest_forum import community

community.open_polls(db, board_ids, 1, user_id)  # the newest open polls of those boards, each with its topic and its board
```

and `forum/_poll.html` shows one, to vote in on that page (`poll`, `base`, `may_vote`, `back`: where the vote returns to). An application's
`forum/_poll_more.html` stands under a topic's poll.

**The discussion of another module's thing.** A module may own a board (`owner`, set by `nest_forum.talk.board`): its topics are the
discussions under what that module shows (proposals, problems reported), on that module's pages, with the forum's replies, polls, reports, mutes,
notices and search. The index does not list such a board and nobody begins, moves or merges topics there from the forum; the links to
them lead to the module's page, by its answer to `forum.home`. How: the docstring of `nest_forum.talk`.

**Moved to another site, step by step** (`moved`, `moved_to`, `moved_title`; `no` by default). An application whose members now meet
elsewhere says how far the move is. `new`: *New topic* leads to `moved_to`, while the topics here are still answered; whoever moderates may
begin one here. `all`: everything is read and nothing written. Both show a notice with the way there. Only the public boards are meant: a
board of a scope (a group's own) goes on as it is. What was typed on a page opened before is kept on the page. Back to `no` at any time. The application
may answer `forum.moved_to` (the request → an address) for a way of its own, one that signs the member in there; templates have `forum_moved()`.

**The limit of a minute** (`posts_per_minute`) is counted as the post is written, with the member's row held: many sent at once do not pass it
together, whatever they are sent through.

**The audit log.** What the moderators and the keepers of the boards do is in auth's audit log: posts hidden, shown again,
kept, or edited by another than their writer, topics, polls, mutes, boards and their moderators. The text of what is hidden,
changed or merged away stays beside the row, under its writer's account, and goes with it; of a deleted topic, its
title and its writer's first post; of a deleted board, only its name and how much was in it. On a site that asks reasons
(`audit_reasons`) the forum's own pages ask for one, except for a moderator's own writing; a mute's reason is the one its
member is told.

**An account that goes** (`account.forget`): what it wrote stays under a deleted account, and all else of its goes: votes, thanks and
support, what it followed, notices, what it had read, choices, mutes, the reports it sent. A report nobody judged yet stays to be judged,
without who sent it. `nest_forum.erase(request, user_id)`, all a member wrote, takes the same first and empties their posts; a topic
others wrote in stays, and is no longer found by its old title. Once a day the mutes that ended go, with their reasons.
`account.export` gives a member's part for the copy of their data.
