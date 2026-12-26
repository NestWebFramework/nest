<!-- nest:readme -->
# Contact

A contact form whose messages are kept for the site's admins, with spam defences and no captcha service.

**Version 0.5.0** · module · works with Nest `>=0.4,<1` · licence MIT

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
| `topic_addresses` | str |  |
| `topic_scopes` | str |  |
| `private_topics` | str |  |
| `member_name` | bool | `False` |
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

**Several teams, a subject each.** What a message is about (`topics`) may say who gets it:

```yaml
  - name: contact
    route: /contact
    config:
      topics: "site = The site; chess = Chess club; data = My data"
      topic_scopes: "chess = club:chess"   # read by who holds contact.manage in club:chess, too
      private_topics: data                 # read only by who holds contact.private
      member_name: true                    # a signed-in member is asked whether to sign
```

The addresses belong in the server's environment, not in a file others see:
`NEST_<APP>__CONTACT__FORWARD_TO` (the general one) and `NEST_<APP>__CONTACT__TOPIC_ADDRESSES="chess = chess@example.org"`.
A subject without its own goes to the general one; no page of the site shows any. A link may choose the subject:
`/contact/?topic=data`.

**Who wrote.** Nobody signed in is named without being asked. One who signs is known by number too: the message goes with
their account, is in what they download, and `nest_contact.erase(request, user_id)` deletes it; of two accounts made one
(`account.join`), it goes on with the one that stays, under its name. A message without a name stays
until its time has passed. Where members may sign (`member_name`), the panel and the mail
say of each name whether it is an account's or only typed. What is older than `keep_days` is deleted once a day; a copy that was mailed is the mailbox's to delete.

**The audit log.** What the administrators do with the messages is in auth's audit log, by number only: nothing a visitor wrote,
nor their name, is kept there. A subject of one part of the site is logged with that part.
