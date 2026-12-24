<!-- nest:readme -->
# Messages

Private conversations between members, with read state and live delivery.

**Version 0.9.4** · module · works with Nest `>=0.2,<1` · licence MIT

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

## Settings

| setting | kind | default |
|---|---|---|
| `max_recipients` | int | `10` |
| `per_hour` | int | `60` |

What each does: the reference page, or the admin panel's Settings.
<!-- /nest:readme -->

**The audit log.** A reported letter hidden or kept is in auth's audit log, under its writer's account; the text of a
hidden one goes from the log with that account.
