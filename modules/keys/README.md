<!-- nest:readme -->
# Keys and devices

Accounts without email or password - kept by a passkey or by its key (a link, a QR code), on any device.

**Version 0.9.0** · module · works with Nest `>=0.5.2,<1` · licence MIT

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
| `panel_only` | bool | `False` |
| `play` | str | `/` |
| `after` | str | `/` |
| `device_days` | int | `365` |
| `new_accounts` | bool | `True` |
| `new_accounts_per_day` | int | `3` |
| `unprotected_days` | int | `14` |
| `inactive_days` | int | `365` |
| `account_actions_per_hour` | int | `10` |
| `after_delete` | str |  |
| `key_with_email` | bool | `False` |
| `adult_age` | int | `16` |
| `invite_roles` | str | `tester` |
| `invite_days` | int | `7` |
| `public_url` | str |  |

What each does: the reference page, or the admin panel's Settings.
<!-- /nest:readme -->
## The key, shown

The account page's *Make a new key* (after a word that the kept key stops working) asks
`POST <route>/cheie/noua.json` (the signed-in owner only, behind the form token; the answer
`no-store`): `{code, link, qr}`, the link with the code after `#` and the same link as an
inline SVG QR code (`segno`), shown in a panel to copy (the clipboard, else the field
selected), send oneself (`navigator.share`), scan with another device's camera or download
as a small file. The key counts as kept (`POST <route>/cheie/salvata.json`) only when its
player says *I kept it* or has copied, sent or downloaded it. A page embedded elsewhere (a
game's book, `[data-keys-own]`) drives the same markup (`data-key-panel`) itself. In a social
app's own browser (`service.in_app`: Facebook, Instagram, Messenger, TikTok…), the start and
account pages say that files do not download there and the account stays in that app.

A new key does not sign out the devices already in. So the answer also says on how many others the account is signed in (`others`; 0 with the
first key its owner sees, which nobody can have learnt), and the panel then offers to sign them out (`data-key-others`), never by itself:
`POST <route>/dispozitive/iesire-toate.json` ends every other session, this one stays, the key stays on the page. It answers
`{ok, passkeys}`: the devices the account's passkeys were set on, for a passkey still comes in, and the page says so. A page that
drives the markup itself should do the same.

## Accounts with a role

A key is a link, good on any device that opens it. So an account with a role that gives rights
(auth's `auth.entrusted`) gets none, neither on its own page nor from the panel. One it had before
still opens the site, but not the admin panel, nor may it add a passkey, once the account has
another way in (its password, a passkey, a hand-off); its owner may stop it (`POST
<route>/cheie/oprire`). An account with nothing but its key keeps the panel, which tells it to set
a passkey. Such accounts are neither cleaned up nor deleted by their owner. A key made in the
panel and every invitation are in the audit log, without the code.

A staff account (auth's) has no key at all: one it had before opens nothing. At its first sign-in it is
offered a passkey (`<route>/acces`), which it may leave for later.

Where the panel asks a step of its own (auth's `panel_step`, below) a key opens nothing of a role, for anyone. There an
account with a role and no email makes and gets keys as any other: without one, a helper who lost every device could not come back at all.

## Opening the panel

With auth's `panel_step`, a passkey opens the admin panel on a device: its button stands on `<auth>/panel`, and asks
`POST <route>/acces/panou`. Only the signed-in account's own passkeys are taken. `panel_only` (off by default) leaves the
module only that: no accounts made here, no keys, no invitations, no page in the panel, no clearing of accounts; the
passkeys are for the team, on a site whose members come in another way.

The first page (`<route>/`) and the key's form take `?next=`, only to the panel or to the step before it, so that a helper sent to sign in goes on
there; any other address is left out. `keys.sign_in` answers where members come in (none with `panel_only`).

## The account's own data, and invitations

The account page (`<route>/cont`) downloads what the site keeps of the account as JSON
(`POST <route>/cont/date`: the account without its password's hash, its devices, its
passkeys' names and dates, its key's dates, and what each module answering
`account.export` adds, under that module's name), and deletes it (`<route>/cont/sterge`,
the word ȘTERGE or DELETE typed; gone as the purge does it, `account.forget` told; never one
with a role that gives rights).

Whoever deletes an account, the module answers `account.forget`: its key and its passkeys go, and its number from the
invitation it came by. Passkey ceremonies nobody finished are deleted once a day.

A one-time invitation makes an account with a role among `invite_roles` (a tester's):

    nest keys invite APP --role tester [--days 7] [--name NAME] [--base https://alfa.example.org]

prints `<base><route>/invitatie#<code>` (the code after `#`, kept only as its SHA-256, good
once, until it ends); the admin panel's *Keys* page makes one too. Opened, it signs that
browser in as a new account with the role and goes to `play`.

Another module makes, extends and takes back invitations with the lookups `keys.invite_make`, `keys.invite_extend` and
`keys.invite_delete`; `by` (what it calls itself) and `why` in their data go to the audit log.
