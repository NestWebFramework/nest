<!-- nest:readme -->
# Chat

Live chat rooms and talks between two, with their history and moderation.

**Version 0.1.0** · module · works with Nest `>=0.2,<1` · licence MIT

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

The site's own rooms (`site.`) are for signed-in members: `GET /<route>/site.room.lobby` shows a
room with a form; new messages arrive live (`chat.room.<key>`).

Settings: `max_length` (characters a message), `per_minute` (messages a member may send),
`keep_days` (a room's history; talks between two are kept), `history` (messages shown).
