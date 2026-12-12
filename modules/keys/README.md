<!-- nest:readme -->
# Keys and devices

Accounts without email or password - kept by a passkey or a downloaded key, on any device.

**Version 0.4.0** · module · works with Nest `>=0.4.7,<1` · licence MIT

| | |
|---|---|
| package | `nest-keys` |
| name in a manifest | `keys` |
| category | admin |
| reference | https://nest-framework.org/docs/reference/modules/keys |

## Using it

In an application's `module.yml`:

```yaml
modules:
  - name: keys
    route: /keys
```

## Settings

| setting | kind | default |
|---|---|---|
| `play` | str | `/` |
| `after` | str | `/` |
| `device_days` | int | `365` |
| `new_accounts` | bool | `True` |
| `new_accounts_per_day` | int | `3` |
| `unprotected_days` | int | `14` |
| `inactive_days` | int | `365` |
| `account_actions_per_hour` | int | `10` |
| `after_delete` | str |  |
| `invite_roles` | str | `tester` |
| `invite_days` | int | `7` |
| `public_url` | str |  |

What each does: the reference page, or the admin panel's Settings.
<!-- /nest:readme -->
## The account's own data, and invitations

The account page (`<route>/cont`) downloads what the site keeps of the account as JSON
(`POST <route>/cont/date`: the account without its password's hash, its devices, its
passkeys' names and dates, its key's dates, and what each module answering
`account.export` adds, under that module's name), and deletes it (`<route>/cont/sterge`,
the word ȘTERGE or DELETE typed; gone as the purge does it, `account.forget` told; never an
administrator's).

A one-time invitation makes an account with a role among `invite_roles` (a tester's):

    nest keys invite APP --role tester [--days 7] [--name NAME] [--base https://alfa.example.org]

prints `<base><route>/invitatie#<code>` (the code after `#`, kept only as its SHA-256, good
once, until it ends); the admin panel's *Keys* page makes one too. Opened, it signs that
browser in as a new account with the role and goes to `play`.
