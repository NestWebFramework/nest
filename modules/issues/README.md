<!-- nest:readme -->
# Issues

Members report what is wrong from inside a site or game, with its context attached; errors nobody reports are caught; the keeper triages them.

**Version 0.4.1** · module · works with Nest `>=0.4,<1` · licence MIT

| | |
|---|---|
| package | `nest-issues` |
| name in a manifest | `issues` |
| category | community |
| reference | https://nest-framework.org/docs/reference/modules/issues |

## Using it

In an application's `module.yml`:

```yaml
modules:
  - name: issues
    route: /issues
```

## Settings

| setting | kind | default |
|---|---|---|
| `kinds` | str | `bug = Something does not work; idea = A proposal (an idea, a wish); other = Something else` |
| `categories` | str | `use = Using the site; content = What it shows; new = Something new; other = Something else` |
| `intro` | str | `Tell us what went wrong: what you did, what you expected, what happened instead.` |
| `min_seconds` | float | `2` |
| `per_hour` | int | `6` |
| `max_length` | int | `4000` |
| `max_links` | int | `5` |
| `context_max` | int | `8000` |
| `screenshot` | bool | `True` |
| `screenshot_max_mb` | int | `5` |
| `screenshot_tries` | int | `10` |
| `client_errors_per_minute` | int | `10` |
| `keep_days` | int | `365` |
| `errors_keep_days` | int | `90` |
| `keeper_token_hash` | str |  |

What each does: the reference page, or the admin panel's Settings.
<!-- /nest:readme -->

**The audit log.** Answers, notes, states, what goes on the board or off it, and deletions are in auth's audit log, those made
through the keeper's API as the *keeper*'s. A reason is asked, on a site that wants them (`audit_reasons`), only to delete a
report, to show a proposal's text to everyone and to take it off the board.
