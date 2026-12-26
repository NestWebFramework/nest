<!-- nest:readme -->
# Icons

An icon for each member, by itself: a stitched motif in a colour, never the same for two, that says nothing of them.

**Version 0.1.0** · module · works with Nest `>=0.5,<1` · licence MIT

| | |
|---|---|
| package | `nest-avatars` |
| name in a manifest | `avatars` |
| category | community |
| reference | https://nest-framework.org/docs/reference/modules/avatars |

## Using it

In an application's `module.yml`:

```yaml
modules:
  - name: avatars
    route: /avatars
```

## Settings

| setting | kind | default |
|---|---|---|
| `changes_a_day` | int | `3` |
| `hold_days` | int | `180` |

What each does: the reference page, or the admin panel's Settings.
<!-- /nest:readme -->
## What a member sees

Nobody chooses or uploads anything: an icon stands beside each name, a motif of 11 by 11 stitches, the same in its eight
directions, white on one of twelve colours. The page `/<route>/` shows a member their own, with the button *Another icon*
(`changes_a_day`). An application puts the same on a page of its own:

```jinja
{% with back = "/me" %}{% include "avatars/_mine.html" %}{% endwith %}
```

`avatars.stays`, answered by the application (an account's number → `True`), keeps a member from changing it: one kept from
writing would come back looking like somebody else.

## Shown beside the names

The hub and the forum do it by themselves. A module or an application with pages of its own asks once for all the members of the page,
then draws each beside its name, with what it showed before where there is none:

```python
from nest_auth import icons_of

icons = icons_of(request, [m.author_id for m in rows])   # {account: {"box", "colour", "path"}}
```

```jinja
{% from "auth/icon.html" import icon %}
{% if icons.get(m.author_id) %}{{ icon(icons[m.author_id]) }}{% else %}{{ letter }}{% endif %} <b>{{ name }}</b>
```

Outside a request (a live message) it is `icons_beside(nest, ids)`: plain values, which a script puts in an `<svg>` with `setAttribute`.
The svg is hidden from screen readers: the name is beside it. It is 32 px until a stylesheet says otherwise; at 26, 39 or 52 px each stitch
is a whole number of pixels.

An icon is the account's. Where an application shows members under other names (a game's characters), do not show it: it would say
whose they are. No address gives an icon for an account's number, so nobody learns from here who has an account.

## How two are kept apart

- **Never the same motif**, whatever the colour: the motif is the table's key.
- **Never two alike in one colour.** Alike means that fewer than 16 of the 121 stitches differ. A stitch is under two pixels at 24 px, so
  one moved in all the eight directions (at most 8) is overlooked; two of them, an eighth of the motif, are seen side by side at that size.
- **Nor in different colours, while there is room.** The first 12 draws must be unlike every other motif, whatever its colour, so that
  who does not see colours tells members apart too. In a count nearly all are so up to 2,000 members; past that, more and more have one like
  theirs in another colour.
- There are only 572 ways to be alike, so a new motif is looked up under each of them by the key, in one question, however many there are.
- Who gives a motif takes the turn first (one row, changed), so two given at the same moment see each other.

**How many fit**: over 1.3 million motifs have between two and three stitches in five sewn. Filled one after the other by the
rule above, one colour alone takes 7,000 (84,000 for the twelve) while a new one needs fewer than 30 draws. In a test, 25,000
members are given theirs with hardly a draw refused by it, and one more costs a few questions of the database. If none is found (each
icon given up takes a place while it is held), the one held longest is given before its time; with none held, the member keeps the letter.
The log says so in both cases.

## What is kept

The motif, the colour, the account's number; the day of the last change and how many there were on it. Nothing is computed
from the member. When an account goes (`account.forget`) its number is taken off the motif, which stays `hold_days` with no link
to anybody, so that no one passes for them; then it is deleted.

## The team

*Icons* in the admin panel: a member found by name, given another icon (the permission `avatars.change`: moderators). The audit log keeps
who did it and for whom.
