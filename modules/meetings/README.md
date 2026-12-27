<!-- nest:readme -->
# Meetings

The next meeting: its day, hour and place on the site, and who comes.

**Version 0.1.0** · module · works with Nest `>=0.5,<1` · licence MIT

| | |
|---|---|
| package | `nest-meetings` |
| name in a manifest | `meetings` |
| category | community |
| reference | https://nest-framework.org/docs/reference/modules/meetings |

## Using it

In an application's `module.yml`:

```yaml
modules:
  - name: meetings
    route: /meetings
```
<!-- /nest:readme -->
A meeting is a title, two lines about it, a day and an hour (the site's own, `application.timezone`), how long it lasts, an address of the
site where it is held, and who may see it. Members say that they come, and take it back whenever they like. On the site alone: no
mail, no calendar file, and nobody counts who was there.

## Who sees one, and who makes one

Without a word from the application, members see all meetings and administrators make them. An application with parts for some of its members
answers two questions:

```python
def audiences(_ask):                             # whom a meeting may be made for, in the form's order
    return [{"key": "members", "label": {"en": "Members", "ro": "Membri"}},
            {"key": "chess", "label": {"en": "Chess players"}, "scope": "club:chess"}]

host.answer("meetings.audiences", audiences)
host.answer("place.access", access)              # who reads "meetings:chess": as for the rooms and the boards
```

- **Who makes one**: whoever holds `meetings.manage` everywhere, or in the audience's `scope`. The right is given to no role by itself.
- **Who sees one**: whom `place.access` says of the place `meetings:<key>` ([who may read a place](../../docs/develop/lookups.md#who-may-read-a-place)):
  `read`; `write`: may say they come; `held`: until when they may not (a mute); `open`: anyone, without an account. Asked on every
  road: the page, the list, the bell, the exports. One not theirs to see answers 404. With `meetings.audiences` answered and `place.access` not, only
  `members` is seen: nothing is opened by an answer that is missing.
- **A visitor** who may see one gets its title, day and hour, and whether it was called off: never the lines, the place or a name.
- **A member who may see one** sees who comes. Of whom they blocked they see neither the name nor the number: answer `people.blocked` (an account's number →
  the numbers of the accounts it blocked; every module's answers count together).

## What is kept

The meetings stay. Who comes is kept until a day after the meeting's end, then deleted (looked at every hour), and is not shown any more once the meeting is over.
When a meeting is made for others than before, the answers given are deleted: those who gave them were told of other readers.
After `gather("place.changed", user_id)` a member no longer comes to what they may no longer see.
`account.forget`, `account.join`, `account.export` are answered.

## For the application

```python
from nest_meetings import coming_up, next_of

next_of(request)                       # the meeting held now, or else the next one, that this reader may see; None
next_of(request, audience="chess")     # ... of one audience
coming_up(request, most=3)             # all those ahead, the nearest first
```

`host.lookup("meetings.next", request)` is the first without importing. In a template, `meetings.next()` and `meetings.next("chess")`, asked only when
the page shows it:

```jinja
{% with meeting = meetings.next() %}{% include "meetings/_next.html" %}{% endwith %}
```

`_next.html` draws nothing when there is none. A meeting is:

| key | |
|---|---|
| `number`, `title`, `href` | its page, a path of this site |
| `lines` | the words about it, a list of lines (empty for a visitor) |
| `starts`, `ends` | moments in UTC, without a zone; `iso`: the first for `<time datetime>` |
| `day`, `hour`, `when` | said in the reader's language: "Wednesday, 20 January", "20:00", "Wednesday, 20 January, at 20:00" |
| `leaf` | `{day: 20, month: "January"}`, for a calendar's leaf |
| `minutes` | how long |
| `state` | `ahead`, `on`, `over` |
| `cancelled` | it was called off |
| `place` | the address where it is held ("": none, or a visitor) |
| `readers` | who sees it, as `auth/place.html` draws it, or `None` |
| `manage` | this reader may change it |
| `coming` | `None` for a visitor, for one called off and for one over; else the next table |

| key of `coming` | |
|---|---|
| `mine` | the reader comes |
| `may` | they may say so now |
| `held` | until when they may not (UTC), or `None` |
| `n` | how many others come |
| `people` | the others, the first to say so first: `{id, name, icon}` |
| `names`, `more` | the names to say in a line (four at most, or three and a number), and how many others there are |
| `action` | where the form is sent: `on=1` or `on=0`, `next` the page to come back to |

`POST <action>` with `Accept: application/json` answers `{coming, n, html}`, `html` being `meetings/_coming.html` drawn again; else it goes back to `next`.
With an `error` (409) when it could not be done: called off or over meanwhile, or kept from writing. `meetings.js`, which that template asks for, puts the answer in place without
loading the page, and then sends the event `meet:answered` (`detail`: `{coming, n}`) up from the element.

Templates, each to be written over by the application's or its theme's `meetings/<file>`: `_next.html` (the next one, around `_card.html`), `_coming.html` (who comes, and the button), `list.html`,
`meeting.html`, `form.html`. Classes: `meet`, `meet-leaf`, `meet-what`, `meet-when`, `meet-coming`, `meet-names`, `meet-mine`, `meet-faces`, `meet-off`, `meet-now`,
`meet-list`, `meet-page`, `meet-form`, `meet-tools`, `meet-next`, `meet-come` (the button's form), `meet-all`, `meet-error`.

A page of the application's own may make them too: `nest_meetings.service.make`, `change`, `cancel` ask nobody's rights: whoever calls has asked.

## The bell

What a member is told of on the site, asked of all modules by whoever draws the bell. Three questions, each asked with `gather`; none of them needs a request.
The keys are dicts, so that a word may be added:

| question | key | answer |
|---|---|---|
| `bell.rows` | `{"user": CurrentUser, "language": "en", "limit": 30, "memo": {}}` | a list of rows, the newest first, `limit` at most |
| `bell.count` | `{"user": CurrentUser, "memo": {}}` | a whole number: how many are new |
| `bell.seen` | `{"user": CurrentUser, "at": datetime}` | `None`; what happened until `at` is no longer new |

- `user` comes with its rights (`current_user(request)`, or `host.lookup("auth.rights", user)`); `memo` is `place_memo(request)` or a dict of the caller's, for `place.access`.
- `at`: a moment in UTC, without a zone. The caller passes the moment it asked for the rows, not the one of the press: what came meanwhile stays new. One in the future counts as now.
- **A row that may not be read by this member now is not there, and is not counted.** The number is of all that is new, also beyond `limit`.

A row:

| key | |
|---|---|
| `at` | when it happened (UTC, without a zone); the bell puts all modules' rows in order by it |
| `kind` | `"<module>.<what>"`: `meetings.start`, `hub.answer`, `hub.name`, `forum.reply`. A CSS class is made of it: `bell-meetings-start` |
| `parts` | the sentence, in order, in `language`: a list of `{"text": "...", "as": ""}`. `as`: `""` the sentence's own words, `who` a member's name, `words` what somebody wrote, `title` what a thing is called |
| `href` | where it leads, a path of this site: the message itself |
| `new` | not seen yet |
| `where` | the small line: the room, the board ("" for none) |
| `by` | the account whose icon stands beside it, or `None` |
| `quiet` | `True`: a soft line without a mark; never `new`, never counted |

Every text is plain: the page escapes it, and nothing in it is markup. All eight keys are always there. The one who draws adds how long ago it was.

```python
{"at": datetime(2027, 1, 20, 18, 0), "kind": "meetings.start", "href": "/meetings/7", "new": True, "where": "", "by": None, "quiet": False,
 "parts": [{"text": "It has begun: ", "as": ""}, {"text": "An evening at the inn", "as": "title"}]}
```

This module tells those who said they come that the meeting has begun, from its start until their answer is deleted. One who says so when it is on already is not told. One
moved to another time tells again. One called off is told of at once, in its place (`meetings.off`), to the same members, and no more once it is held after all.
