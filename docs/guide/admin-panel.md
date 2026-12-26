---
title: "The admin panel"
description: "How a Nest application's admin panel is made from its modules: settings, themes, modules, languages, accounts, roles and per-module pages."
---

# The admin panel

Every Nest application has one admin panel, and nobody writes it. The `admin` module
is a shell; each module the application includes adds its own pages to it. Two sites
made of the same modules have the same panel.

## Adding it

Include `admin` once, at a route. It needs `auth` for accounts:

```yaml
modules:
  - name: auth
    route: /cont
    core: true
  - name: admin
    route: /admin
    core: true
```

Marking both `core: true` means nobody can disable the panel from inside the panel.
An application without the `admin` module serves no admin pages; if its modules
have some, it says so at start.

## Home

The home page (`/admin/`) shows a tile for each part of the panel the signed-in user
may open, with a one-line description.

![The admin panel's home, with a tile for each module](../images/admin/dashboard.png)

- Administrators see **Settings**, **Themes** and **Modules** first.
- Then a tile per module page, in the order the modules ask for (`order` in their
  manifest), showing only those the user's roles open.

### The waiting badges

Some tiles carry a number: how many things wait for someone. The comments module
counts comments waiting for a moderator. Any module can add one by answering the `admin.waiting`
lookup with a count (it is given the request: count what this person may see); the home page gathers them. A badge is shown only when the
count is not zero. The same numbers are on the bell, in the menu and on the phone's bottom bar.

## Roles

The panel shows each person only what their roles open.

| Role | What it opens |
|---|---|
| `admin` | Everything, including Settings, Themes, Modules, Languages and Accounts. `admin` has every other role. |
| `editor` | Content, galleries, maps, SEO, redirects, translations |
| `moderator` | Comments and the forum |

Roles are given in **Accounts**, or when an account is created:

```sh
uv run nest auth create-user APP ana@example.org --role editor --password-stdin
```

## Settings

**Settings** (`/admin/settings`) holds every package's settings,
a tab per module, in the order the application starts them. Each setting shows its
label, its description and its current value, and saving writes it to the
workspace's settings store, where it wins over the manifest's value.

- A value set in the **environment** (`NEST_<APP>__<MODULE>__<KEY>`) is shown but
  locked: the environment always wins.
- A **secret** is never shown.
- A setting can be **reset** to the value it would have without the panel.
- A module may check values before they are saved and refuse wrong ones with a
  message.
- Most changes apply at once. A setting marked `restart: true` decides which routes
  exist, so saving it remakes the application.

Only settings a package marks as editable appear here (settings are editable unless
the manifest says `editable: false`). A number may have bounds (`min`, `max`); a value
outside them is refused.

Administrators see every tab. A module may let another role change its own settings
(`admin: settings_role: editor`): such a user sees **Settings** in the menu with only
those modules' tabs, and a **Settings** tab beside the module's own pages, without the
rest of the site's settings. The role also needs the permission `panel.settings`, which it holds
unless the application (auth's `revokes`) or the matrix takes it away. Saving writes only what was
changed, and each change is in the audit log (a secret's without its value).

## The audit log

**Audit log** (`/admin/auth/audit`, permission `audit.view`: the administrators, and the roles the matrix gives it) shows what the
team did, the last first: who, what, to whom, why, and what was before and after. The lists above it choose a person, an act,
a name and the days; **Older** goes back. An act that was refused, or broke off, says so. **Download as CSV** takes the rows
shown, up to `audit_export_most`, and is itself in the log; what members wrote stays out of the file.

Nobody can delete or change a row, an administrator neither: the database refuses. When a member's account is deleted, their
name and what they wrote leave the log, and what was done stays.

With auth's setting `audit_reasons` on, every act of the panel asks **why**, in a few words without emails in them, and
is not done without an answer. It is off at first; acts on the team's accounts and rights always ask.
How a module writes in it: [The audit log](../develop/audit-log.md).

### The Themes tab

The last tab, **Themes**, holds the settings of every installed theme, each theme in
a tab of its own under it, the theme in use first. A theme's settings are things like
its tagline, its menu or its footer links. The values an application gives in
`application.theme_settings` are its starting values.

![Settings, Themes tab](../images/admin/settings-themes.png)

## Themes

**Themes** (`/admin/themes`, administrators only) lists the installed themes, each
drawn in its own colours, with badges for the one in use, the application's default,
and the theme it is built on.

![The themes page, each theme with a preview of its colours](../images/admin/themes.png)

| Button | What it does |
|---|---|
| **Preview** | Shows *you* the site in that theme for up to an hour, with a bar to go back. Everyone else still sees the theme in use. |
| **Settings** | Opens the theme's tab under Settings → Themes |
| **Use this theme** | Tries the theme first (renders the home page, a missing page and the panel's frame), keeps the choice in the workspace, and reloads the site |

A theme that cannot render those pages is refused, so a broken theme can never take
the site, or the panel needed to switch back, down with it. The page ends with the
latest changes: who switched, to what, and whether it worked. See
[Themes](../themes.md).

## Modules

**Modules** (`/admin/modules`, administrators only) has four tabs:

| Tab | What it does |
|---|---|
| **Installed** | Every module by state (core, locked; enabled; disabled; installed, not used), with the version it runs, the registry's newer one when there is, and where its database stands. Disable, enable, add at an address, uninstall (its name typed to confirm), **Update to …** |
| **Updates** | What the registry has newer for this Nest, each with **Update**, and **Update all** when there are several |
| **Registry** | The packages of the Nest registry (registry.nest-framework.org, or `NEST_REGISTRY_URL`) that work with this site's Nest, searched by word and kind. A module not installed is **added**: its newest version, with the Nest packages it needs, then enabled at an address. A theme is installed (then chosen in Themes) |
| **History** | Every change, done or refused: who, what, when (`data/modules.log`) |

A module's own page (its name in the list) shows its **versions**: every release in the
registry, those that work with this Nest marked, **Use this version** on any (newer or
older), and **Back to the image's version** when one was chosen here. It also shows its
**migrations**: each revision, which are applied, the one its code expects, and **Up to
here** / **Down to here** on any (or down to nothing, its tables removed). A module that keeps a
history which must not be lost says `db: {only_up: true}` (Accounts: the audit log): from the panel
it takes no older version, no migration down and no uninstalling; the command line still may.

The Registry tab shows only what fits the site: packages made for its type
(`application.type`: site, game, registry, keeper; each package's `fits`), not the parts
a module brings with it, nor interfaces and providers (the server's
administrator sets those up). **Show everything** lists the others, without Add. A
category filter narrows it (content, community, media, maps…).

After a module is added, its page offers **Place it on the site**: a link to its pages in
one of the site's menus, its shortcodes to paste in a page, and its blocks to place in
one of the theme's regions (the home page among them). Nothing in the site's code
changes; each placement is edited later in Content → Menus or Themes → Regions.

How a version change is made, and why it survives restarts, is in
[Modules: versions and migrations](../modules.md#versions-and-migrations).

## Languages

**Languages** (`/admin/languages`, administrators only) chooses which languages the
site is in and which one is the default. The manifest's `application.languages` is
the starting set; the choice is kept in the workspace and applied by remaking the
site. Adding a language changes no table: translated text is stored as rows. See
[Languages](../languages.md).

## Accounts

**Accounts** comes from the `auth` module (at `/admin/auth`, administrators only). It
lists every account with a search box, and opens one to:

- change its roles;
- make it active or inactive (an inactive account cannot sign in);
- sign it out everywhere, ending all its sessions.

Whether visitors may register themselves is the `auth` module's
`allow_registration` setting, off by default.

### The team

**The team** (`/admin/auth/team`) lists the accounts that have rights here: their role, whether they have a
passkey, their last sign-in and state. **New staff account** makes one for a person who helps: a name, an
email, a role and why. You get a link to send them; with it they set their own password, once, within two
days (`password_link_days`). Nobody else knows the password, and you never choose it. Give the account another role
while the link waits and the link ends: make a new one on its page.

A staff account is for the panel alone. It is signed in for three days after its last use and fourteen at
most (`staff_session_days`, `staff_session_most_days`), has no key, and is suspended rather than deleted:
suspended, it is signed out at once and its name stays in the audit log.

**The panel's own step.** Where the site turns it on (`panel_step`, in the settings of *Accounts*), being signed in is not enough for the
panel, nor for what a role gives on the site's other pages: each device confirms once more, every twelve hours, with its fingerprint, face or PIN, or
with a password. With `panel_leads` those pages lead a helper to it and back, instead of refusing. A sign-in with an email and a password, or from a keeper, is that already. For a helper with no email, open
their page in *Accounts*:

- **Make a link to set it**, when they have no way into the panel yet: send it to them; signed in as they always are, they open it and choose.
- **They lost their device**: signs them out everywhere, ends the ways they had, and gives you such a link. If they have no key left to
  sign in with, make them a new one in *Keys* first. An account with an email comes back with its password.
- **Take this device off**, beside each device listed there: ask them whether they know it. One set before they had the role signs in, but does not open the panel.

Your own devices are listed on *Your own ways into the panel* (in the panel's menu).

**Roles and rights** (`/admin/auth/matrix`) shows what each role may do. **Change the rights** opens the
ticks; saving asks why, and the reason is kept in the audit log.

## Module pages

Each module with admin pages is mounted at `<admin route>/<module>`:

| Page | Module | Role | What it is for |
|---|---|---|---|
| Content | `content` | editor | Pages, articles, categories, the trash, revisions |
| Galleries | `gallery` | editor | Albums and galleries, uploads, the photos' order |
| Maps | `maps` | editor | Maps and their markers |
| Comments | `comments` | moderator | Comments waiting, approved, and marked spam |
| Forum | `forum` | moderator | Boards, topics and posts |
| SEO | `seo` | editor | How each page shows in search results, and what is missing |
| Redirects | `redirects` | editor | Old addresses and their hit counts |
| Translations | `translations` | editor | What is missing or outdated in each language |
| Accounts, The team, Roles and rights | `auth` | admin | Accounts, who has rights here, what each role may do |

The guides describe them: [Content and media](content-and-media.md),
[Community](community.md), [Search and SEO](search-and-seo.md).

A module declares its listing in its manifest:

```yaml
admin:
  title: Galleries
  order: 14
  role: editor
  description: "Albums and galleries: make them, upload and order their photos."
```

and gives its pages with `host.admin(router)` in its setup.

### The menu's groups

The menu clusters the pages: each module's `admin: group:` names its group by an
identifier (Nest's own: `content`, `community`, `site`), and a group opens to its pages; the one holding
the page shown is open. A page without a group is a link of its own. The panel's own
pages (Settings, Modules, Languages, Themes) are in `site`, at the end. An application
may regroup and order them:

```yaml
application:
  admin_menu:
    - {group: community, modules: [forum, comments, messages]}
    - {group: content, modules: [content, gallery, maps]}
```

Nothing is found by its words: a group's label is `group@<id>` in a catalog
(`"group@community": "Comunitate"`), a page's title is its module's `@admin.title` (see
[catalogs](../develop/templates-and-assets.md)), and the manifest's English is what
shows when no catalog says otherwise. See [A module](../develop/a-module.md).

### Links of the application's own

A large application may lay its menu out by the work people do instead of by its modules. A group then says its
`links`, and a link the pages behind it: it leads to the first one open to the user, and each is a tab above the page.
Without `links` a menu is as above.

```yaml
application:
  admin_menu:
    - links:                                   # without a group: links that stand alone
        - {title: History, pages: [auth/audit], permission: audit.view, phone: 2}
    - group: community
      links:
        - title: To moderate
          phone: 1
          pages:
            - comments/                        # a module's first page: its own title
            - messages/
            - {path: /forum/reports, title: Forum, permission: forum.moderate}   # one of the site's pages
    - group: shops
      for: [manager]
      links:
        - {title: Prices, pages: [{path: "shop/*/prices", title: Prices}, {path: "shop/*/till", tab: false}]}
```

| Key | Of | Meaning |
|---|---|---|
| `for` | a group, a link | the roles shown it (and those that include them) |
| `permission` | a link, a page | who is shown it, by a permission |
| `title` | a link, a page | its words, `menu@<title>` in a catalog (`"menu@History": "Istoric"`); a page without one takes its module's |
| `path` | a page | `<module>/<path>`; `/<path>` is the site's own; everything below the address is the same page's, unless another is named |
| `tab: false` | a page | its addresses belong to the link, without a tab |
| `phone` | a link | its place on the phone's bar, from 1; what is left there goes to the first groups |

- A `*` stands for one part of an address: `shop/*/prices` is every `shop/<one>/prices`. The menu leads to `shop/prices`, which
  the module must answer, usually by sending on to the one last shown.
- **No page is lost.** One that no link names stays in its module's own group; one that is named before its module has it is
  passed over until it does.
- `for` and `permission` only hide. Who may open a page is still what the page asks.
- A module's settings stay a tab after the link's pages, for those who may change them.
- The first link of the menu, the panel's home, is `menu@Overview` where a catalog wants another word for it.

## Its frame: standalone or site

By default the panel is a page of its own (`admin_frame: standalone`): not the site's
theme or menus, only what working in the panel needs, styled with the theme's colours.
An application can instead put the panel inside the site's own frame:

```yaml
application:
  admin_frame: site
```

The panel's language can be limited too: `application.admin_languages` lists the
languages it can be read in (empty: the site's languages).

### Its colour

The panel takes the theme's accent. An application whose accent is a red may give its panel a calm one,
so that red there means trouble alone:

```yaml
modules:
  - name: admin
    route: /admin
    config: {accent: blue}      # theme (the default), blue, slate or violet
```

An administrator may change it in Settings → Admin panel. It holds in the panel's own frame; inside the site's
(`admin_frame: site`) the site's colours do. An application with a colour of its own sets `--accent` and
`--accent-text` on `.panel-shell` in its `admin_styles`. The site's own pages (the sign-in) keep the theme's: an application
that wants them alike sets the same two on `:root` in its `styles`.

## The panel's pieces

For any module's admin page (nest-admin 0.8 or later: `deps: {admin: ">=0.8,<1"}`). They all work without a
script; the panel's own (`panel.js`) adds to them.

```jinja
{% extends "admin/layout.html" %}
{% import "admin/ui.html" as ui with context %}
```

`with context` is needed: the pieces speak the reader's language.

### Colours and states

| Token | Class | For |
|---|---|---|
| `--danger` | `.error`, `.badge.danger`, `.notice.danger`, `button.danger` | trouble, and an act that cannot be undone |
| `--warn` | `.warn-text`, `.badge.warn`, `.notice.warn` | what needs a look |
| `--ok` | `.ok`, `.badge.ok`, `.notice.ok` | in order, done |
| `--info` | `.badge.info`, `.notice.info` | under way, to know |
| `--neutral` | `.muted`, `.badge` | the rest |

A state is always a dot and a word:

```jinja
{{ ui.state("up") }}                                       {# its own word: "working" #}
{{ ui.state("down", _("down for {t}", t=admin_lasted(7200))) }}
{{ ui.state("running", live="alfa-state") }}               {# its word follows a live topic #}
```

The kinds: `up`, `ok`, `warn`, `held`, `down`, `running`, `paused`, `unknown`. In a script or in Python the markup is
`<span class="state-label down"><span class="state-dot down" aria-hidden="true"></span><span>…</span></span>`.

### The title and where one is

One `<h1>` a page. `ui.head` puts the page's actions beside it:

```jinja
{% call ui.head(world.name, note=_("On server 1")) %}<a class="button" href="…">{{ _("Upgrade") }}</a>{% endcall %}
```

The breadcrumb ends with the page itself. Below the menu's link it takes the first part of the page's `title` block
(the words before ` · `); a page deeper than that says its own steps:

```jinja
{% set admin_trail = [(_("Worlds"), base ~ "/"), (world.name, None)] %}
```

A module whose pages share a step answers the `admin.trail` lookup instead. A bar above the pages (`admin.bar`) names what
they are about with `<p class="panel-context">`, never with an `<h1>`.

### Tabs

`<nav class="tabs" aria-label="…">` with links, the current one `aria-current="page"`, a second level `class="tabs
subtabs"`. Up to 64rem wide they are one row that slides, the current one in view, faded with an arrow where there is
more; wider, they wrap. `class="tabs tabs-strip"` is one row at any width.

### Tables

A table in `<div class="table-wrap cards-on-phone">` is read on a phone as a card a row: each value beside its column's
heading (the script copies them from the `<thead>`; `data-label` on a cell says it otherwise). Classes on the cells:

| Class | What it does |
|---|---|
| `cell-title` | the important one: first on the card, its heading |
| `cell-shrink` | as narrow as its words, on one line (a number, a date, a version, a state) |
| `cell-grow` | the long text: the room that is left |
| `cell-clip` | one line, cut with an ellipsis |
| `cell-extra` | not shown on a phone |

Or whole, from data (a cell is words, markup, or `{"text", "href"}`):

```jinja
{{ ui.table([("#", "cell-shrink"), (_("Report"), "cell-title cell-grow"), (_("State"), "cell-shrink")],
            rows, empty=_("No report."), caption=_("Reports")) }}
```

`admin/overview.html` takes `cards=True`. A table with a phone layout of its own has the class `own-phone`; any other
scrolls sideways in its box.

### Refusals and notices

Nothing to write: a panel form refused with `HTTPException(400, _("why"))` (or 409, 413, 422, 5xx) comes back to the page
it was sent from, with the reason atop it and what was typed put back (never a password, a token or a key). Only a
browser's form: scripts, htmx and API clients get the status and the JSON as before. Any other error inside the panel is a
page of the panel, with its reason and a way back. `toast(request, _("Saved."))` is shown atop the next page when the
application has no notifications module.

- `nest_admin.refuse(request, text, back=None, form=None)` sends back to a page of your choice.
- `admin_kept`, in a template, is what was typed: `value="{{ admin_kept.get('note', w.note) }}"` fills the field without a
  script too. A text over 1000 characters does not travel: `panel.js` keeps a form's long texts in the tab and puts them
  back; without script the page says that it was not kept.

### A question before a risky act

In the page, a dialog; without a script the same form opens in place:

```jinja
{% call ui.confirm(base ~ "/stop", _("Stop"), title=_("Stop {name}?", name=w.name),
                   facts=[_("{n} are playing now", n=12)]) %}
  <label>{{ _("Why") }} <input name="why"></label>
{% endcall %}
{{ ui.confirm(base ~ "/delete", _("Delete…"), title=…, facts=[…], typed=w.slug, button=_("Delete it"), look="danger") }}
```

It is a form of its own: never inside another. `typed` asks for a name to be typed. The server checks, whatever the page did:

```python
form = await request.form()
if not confirmed(form, typed=w.slug):       # without typed: that it was confirmed
    return ask(request, form, title=…, facts=[…], button=_("Delete it"), typed=w.slug)
```

`ask` answers with the question as a page of its own, whose button sends the same values again. So a button with several
addresses (`formaction`), or a form from before, needs only the check on the server. A client that reads no page (no
`text/html` in its `Accept`) gets a 409 with `{"detail": "confirmation needed", "confirmed": <what to send>}`.

### Times

```jinja
{{ ui.when(w.checked_at) }}            {# 3 min ago; the date once it is a week old #}
{{ ui.when(w.down_since, "since") }}   {# 1 day 21 h #}
{{ ui.when(job.started_at, "exact") }} {# 23.12.2026 10:49 #}
{{ admin_lasted(seconds) }}            {# 2 h 5 min #}
```

The other reading is on hover (on a phone, at a tap), with the time zone: the application's `timezone`, **UTC when it
sets none**. A time without a zone is UTC, as the database keeps it; ISO text and seconds are taken too. In Python:
`nest_admin.when(request, value, mode)`, `nest_admin.lasted(request, seconds)`.

### Numbers

What a module answers to `admin.waiting` is on the bell, beside its link in the menu and on the phone's bottom bar. A link
given through `admin.menu` may carry a `count`. A module may choose the bar's links by answering `admin.bottom` with up to
four `{"href", "title", "here", "count"}`, each with an `icon` if it likes (`place`, `list`, `flag`, `bell`). Under an accent
of the panel's own these numbers wear it; `"trouble": True` keeps one red (and the bell), for a count of what is wrong. The
same on a tab: `<span class="count warn">` waits, `<span class="count trouble">` is wrong; on a tile: `waits` and `warn`.

On the home, a panel (`admin.dashboard`) with `"first": True` stands before all the others, whatever its width: what is wrong now.

### Charts

`nest_admin.charts` draws on the server, without a library; `charts.js` adds the reading by hand. Both stand without script.

```python
from nest_admin import charts

charts.line({"a": points, "b": other}, labels={"a": "First", "b": "Second"}, title="Visits", lang=lang)
charts.line({"a": points}, title="Visits", times="Europe/Bucharest",  # the x values are moments, in seconds
            gap=300, zoom=True, id="visits",
            marks=[{"x": at, "said": "Release 1.2", "kind": "release s0"}],  # s0: in the first series' colour
            spans=[{"from": a, "to": b, "said": "down", "kind": "down"}],
            limit=80, limit_said="alert", unit="%")
charts.spark(points, label="Visits", limit=80, unit="%", lang=lang)
```

A point is `[x, value]`; a value of `None`, or two points further apart than `gap`, breaks the line: what was not measured is
never drawn. Eight series at most, on one axis, which starts at zero unless `zero=False`; it then says where it starts. With
`zoom=True`: "−", "+" and "All", a stretch drawn with the mouse, two fingers on a phone; the keys "+", "-", "0" and the arrows.

New points, from the page's own script: `nestCharts.add("visits", {points: {a: [[x, value]]}, keep: 86400})` (`keep`: how
much of the x axis stays), with `marks` and `dates` if there are any; `nestCharts.zoom("visits", from, to)`;
`nestCharts.setup(element)` for a chart put in the page later (htmx's parts are found by themselves).
