<!-- nest:readme -->
# Accounts

Accounts with roles, sign-in and sign-out, server-side sessions on the bound database, and the dependencies other modules protect routes with.

**Version 0.12.2** · module · works with Nest `>=0.5,<1` · licence MIT

| | |
|---|---|
| package | `nest-auth` |
| name in a manifest | `auth` |
| category | admin |
| reference | https://nest-framework.org/docs/reference/modules/auth |

## Using it

In an application's `module.yml`:

```yaml
modules:
  - name: auth
    route: /auth
```

## Settings

| setting | kind | default |
|---|---|---|
| `after_register` | str | `/` |
| `allow_registration` | bool | `False` |
| `first_account_admin` | str | `auto` |
| `unique_names` | bool | `False` |
| `reserved_names` | str |  |
| `session_days` | int | `14` |
| `min_password_length` | int | `10` |
| `login_attempts` | int | `5` |
| `lockout_minutes` | int | `15` |
| `account_attempts` | int | `3` |
| `address_attempts` | int | `20` |
| `registrations_per_hour` | int | `5` |
| `implies` | str |  |
| `grants` | str |  |
| `handoff_key` | str | *(secret)* |
| `handoff_roles` | str | `keeper,admin,gamemaster,moderator,editor,viewer` |

What each does: the reference page, or the admin panel's Settings.
<!-- /nest:readme -->
## A session and its cookie

A session slides forward while it is used (`session_days`, or the span another module signed the
browser in for: a device's year), at most once an hour, and the answer to the request that slid it
gives the browser its cookie anew for as long. An answer that sets or deletes that cookie itself, or
that a shared cache may keep, is left as it is (the next slide renews it). With an engine process,
the worker that slides the session tells the engine, whose answer carries the cookie.
