<!-- nest:readme -->
# Content

Pages, posts and any declared content type with custom fields; categories and tags; menus; media in nest.storage; revisions; search; a WordPress importer that keeps the old addresses.

**Version 0.3.3** · module · works with Nest `>=0.4,<1` · licence MIT

| | |
|---|---|
| package | `nest-content` |
| name in a manifest | `content` |
| category | content |
| reference | https://nest-framework.org/docs/reference/modules/content |

## Using it

In an application's `module.yml`:

```yaml
modules:
  - name: content
    route: /content
```

## Settings

| setting | kind | default |
|---|---|---|
| `pictures_open_large` | bool | `False` |
| `rating` | str |  |
| `home` | str |  |
| `per_page` | int | `10` |
| `media_max_mb` | int | `10` |
| `trash_days` | int | `30` |
| `site_url` | str |  |

What each does: the reference page, or the admin panel's Settings.
<!-- /nest:readme -->

**The audit log.** What the editors do is in auth's audit log: pages and articles written, changed (which fields; of a long text
only its length), put in the trash, brought back or deleted for good, categories and tags, pictures, menus and
their links. No reason is asked for them.

**An editor's account deleted** (`account.forget`): the pages and pictures stay, with no account behind them. `account.join` gives
them to the account that stays, and `account.export` lists them.
