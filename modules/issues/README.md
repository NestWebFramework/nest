<!-- nest:readme -->
# Issues

Members report what is wrong from inside a site or game, with its context attached; errors nobody reports are caught; the keeper triages them.

**Version 0.5.1** · module · works with Nest `>=0.4,<1` · licence MIT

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
| `writer_choice` | bool | `False` |
| `private_kinds` | str | `abuse` |
| `feed_to` | str |  |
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
**Who may see a report.** With `writer_choice` on, the form also takes a short title and asks who may see the report: the team
alone (chosen beforehand), or the other members too. Under *To be shown*, an admin reads the second kind and shows it, its title and
text, on the board, or keeps it private with a word to its writer. The writer may make it private again at any time, or let it be seen
later. What was sent before the setting was on is nobody's but the team's; a kind in `private_kinds` is never offered it, whatever a
form says. The team may still publish a problem under a title of its own, without its writer's words.

**Telling another site.** `feed_to` names one site that this one vouches to (the `vouch` module). Its server may read
`<route>/_feed/v1`, signed with the key the two share; for anybody else there is nothing there. It is told of each report on the
board: number, kind, title, category, state, the versions it was found and fixed in, the days, the answers to everyone, and the text
where its writer said yes. A proposal is told only with its writer's yes. Never told: who wrote it, their place, picture and context,
the private answers and notes, who answered, the hour. A report taken back is not in the next answer.

```json
{"format": 1, "categories": {"trade": {"en": "Trade"}}, "next": 0, "issues": [
  {"id": 212, "kind": "bug", "title": {"en": "The sellers come late"}, "text": "…", "category": "trade", "status": "fixed",
   "found_in": "1.4.0", "fixed_in": "1.4.1", "sent": "2026-12-25", "steps": {"seen": "2026-12-25", "fixed": "2026-12-26"},
   "answers": [{"day": "2026-12-26", "text": "…"}]}]}
```

`next`, when not 0, is what to ask the rest with (`?after=`). `reason` stands beside `wontfix`, `duplicate_of` beside `duplicate`.

**The audit log.** Answers, notes, states, what goes on the board or off it, and deletions are in auth's audit log, those made
through the keeper's API as the *keeper*'s. A reason is asked, on a site that wants them (`audit_reasons`), only to delete a
report, to show a proposal's text to everyone and to take it off the board.
