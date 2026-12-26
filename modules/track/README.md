<!-- nest:readme -->
# Steps and support

For other modules: the dated steps of a proposal or a problem, one support a member, tags, duplicates joined.

**Version 0.1.0** · module · works with Nest `>=0.5,<1` · licence MIT

| | |
|---|---|
| package | `nest-track` |
| name in a manifest | `track` |
| category | community |
| reference | https://nest-framework.org/docs/reference/modules/track |

## Using it

In an application's `module.yml`:

```yaml
modules:
  - name: track
    route: /track
```
<!-- /nest:readme -->
Nothing here is a page. A module that shows proposals, problems or requests keeps its own table of them and asks this one for the rest,
by its own word for the kind and the thing's number:

```python
from nest_track import service as track

track.move(db, "requests", 14, "accepted", by=user.id, note="With the next version.")
life = track.life(("asked", "accepted", "done"), track.history(db, "requests", 14))
track.support(db, "requests", 14, user.id)               # once a member; on=False takes it back
track.supporters(db, "requests", [14, 15], user.id)      # ({14: 38, 15: 2}, {14})
track.join(db, "requests", 15, 14)                       # 15 is the same as 14: its supporters count there, each once
track.save_tags(db, "requests", "club:chess", [(None, {"en": "Rules", "ro": "Reguli"})])
```

A step outside the list given to `life` ("not now") stands at the end, after those reached. `track/_life.html` draws them (a line of days, a
column on a phone) and `track/_support.html` is the button. Who may move, tag or join, and the audit log, are the other module's;
a discussion under it is the forum's (`nest_forum.talk`).

The module answers `account.forget` (a member's support goes, the steps stay without a name), `account.export` and `account.join`: of two accounts made one, what
either supported is supported once. `withdrawn_support(s, kind, user_ids, items)` takes back, in a session of yours, the support of
one's own things; `erase_support(db, kind, user_id)`, all that a member gave to a kind.
