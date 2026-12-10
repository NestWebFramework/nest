<!-- nest:readme -->
# Messages

Private conversations between members, with read state and live delivery.

**Version 0.4.0** · module · works with Nest `>=0.2,<1` · licence MIT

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

## Settings

| setting | kind | default |
|---|---|---|
| `max_recipients` | int | `10` |
| `per_hour` | int | `60` |

What each does: the reference page, or the admin panel's Settings.
<!-- /nest:readme -->
