<!-- nest:readme -->
# Contact

A contact form whose messages are kept for the site's admins, with spam defences and no captcha service.

**Version 0.4.1** · module · works with Nest `>=0.4,<1` · licence MIT

| | |
|---|---|
| package | `nest-contact` |
| name in a manifest | `contact` |
| category | community |
| reference | https://nest-framework.org/docs/reference/modules/contact |

## Using it

In an application's `module.yml`:

```yaml
modules:
  - name: contact
    route: /contact
```

## Settings

| setting | kind | default |
|---|---|---|
| `intro` | str | `Write to us: a correction, a proposal, a story, an old photograph. We read every message.` |
| `topics` | str | `correction = A correction; proposal = A proposal; story = A story or a photograph; other = Something else` |
| `privacy_url` | str |  |
| `min_seconds` | float | `4` |
| `per_hour` | int | `3` |
| `max_links` | int | `3` |
| `max_length` | int | `5000` |
| `photos` | int | `3` |
| `photo_max_mb` | int | `8` |
| `photo_tries` | int | `10` |
| `photos_waiting_max` | int | `300` |
| `album` | str | `fotografii-vizitatori` |
| `album_title` | str | `Visitors' photos` |
| `keep_days` | int | `365` |
| `forward_to` | str |  |

What each does: the reference page, or the admin panel's Settings.
<!-- /nest:readme -->

**The audit log.** What the administrators do with the messages is in auth's audit log, by number only: nothing a visitor wrote,
nor their name, is kept there, since they have no account whose going would take it away.
