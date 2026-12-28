<!-- nest:readme -->
# Contact

A contact form whose messages are kept for the site's admins, with spam defences and no captcha service.

**Version 0.6.2** · module · works with Nest `>=0.4,<1` · licence MIT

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
| `check` | bool | `False` |
| `check_bits` | int | `17` |
| `check_questions` | str |  |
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
| `mail_most_a_day` | int | `0` |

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

**Letters sent by programs.** The hidden field, the wait, the limits by address and on links are always there. Three settings more,
off by default, and nothing of them is asked of another site:

```yaml
    config:
      check: true
      check_questions: "What colour is snow? = white; How many legs has a dog? = 4 | four"
      mail_most_a_day: 20
```

- `check`: the visitor's browser finds, by itself and in a worker, a number whose SHA-256 with the form's stamp begins with
  `check_bits` zero bits. It begins when a field is first touched; *Send* pressed before it is ready says *Checking…* and sends by
  itself. 17 bits are about 130,000 tries: a fraction of a second on a computer, a second or two on an old phone; each bit more doubles
  it. A stamp is good for a day and for one message accepted (a hash of it is kept until then); a form refused for its words stays good.
  The same message sent twice is kept once; with an email added, signed, or on another subject it is another. An IPv6 home (/64) is one address.
- Without scripts, or when the work fails, one of `check_questions` is asked, chosen by the stamp. Capitals, accents, spaces and signs
  do not count in the answer; ten wrong ones an hour from one neighbourhood (/24; of IPv6, /48) and it must wait. The site's
  locales translate the question; its answers in every language stand together. With no question set, the form says it needs scripts.
- A signed-in member is asked the same as a visitor: to spare them, the site would have to note which account wrote, and
  the form promises that a message without a name does not say.
- **To check**: with `check`, a message with something unusual about it waits under that name in the panel, not mailed, with why:
  the same words (60 letters at least), or nearly, came in the last two days from another address (not the writer's own, by their email or
  account, corrected once from another network); links to other sites, sent
  without scripts; no letter of an alphabet the site's languages use; many messages in ten minutes from one neighbourhood. *It is all
  right* makes it a new message, mailed then; else it is deleted. Who reads it is said by its subject, as for any other.
- `mail_most_a_day`: at most so many mails in any 24 hours, for the whole site and all its workers (one the mail server refused counts too,
  and the panel says that it was not mailed);
  the last says that the next ones wait in the panel, and the panel says how many were not mailed. It works without `check` too.

A theme with a `contact/form.html` of its own puts `{% include "contact/_check.html" %}` in the form, before its button: without it
nobody can send once `check` is on.

**The audit log.** What the administrators do with the messages is in auth's audit log, by number only: nothing a visitor wrote,
nor their name, is kept there. A subject of one part of the site is logged with that part.
