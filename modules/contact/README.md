<!-- nest:readme -->
# Contact

A contact form whose messages are kept for the site's admins, with spam defences and no captcha service.

**Version 0.1.0** · module · works with Nest `>=0.4,<1` · licence MIT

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

A page may send a visitor with the page in hand: `/contact/?despre=/localitati/feldru/`.

## Settings

| setting | kind | default |
|---|---|---|
| `intro` | str | `Write to us: a correction, a proposal, a story, an old photograph. We read every message.` |
| `topics` | str | `correction = A correction; proposal = A proposal; story = A story or a photograph; other = Something else` |
| `privacy_url` | str | `` (the consent module's page) |
| `min_seconds` | float | `4` |
| `per_hour` | int | `3` |
| `max_links` | int | `3` |
| `max_length` | int | `5000` |
| `keep_days` | int | `365` |

Messages are read in the admin panel (Contact); the keeper is told how many are new
(`agent.attention`). An email relay may come later, as its own module.
