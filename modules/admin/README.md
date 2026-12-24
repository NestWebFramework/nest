<!-- nest:readme -->
# Admin panel

One admin shell gathering the admin pages of every module an application includes.

**Version 0.8.1** · module · works with Nest `>=0.4.3,<1` · licence MIT

| | |
|---|---|
| package | `nest-admin` |
| name in a manifest | `admin` |
| category | admin |
| reference | https://nest-framework.org/docs/reference/modules/admin |

## Using it

In an application's `module.yml`:

```yaml
modules:
  - name: admin
    route: /admin
```

## Settings

| setting | kind | default |
|---|---|---|
| `accent` | str | `theme` |

What each does: the reference page, or the admin panel's Settings.
<!-- /nest:readme -->

## The panel's pieces

For any module's admin page, all working without a script:

```jinja
{% extends "admin/layout.html" %}
{% import "admin/ui.html" as ui with context %}
{% block title %}{{ site.name }} · {{ app.title }}{% endblock %}
{% block admin_content %}
{% call ui.head(site.name) %}{{ ui.confirm(base ~ "/stop", _("Stop"), title=_("Stop it?"), facts=[…]) }}{% endcall %}
<p>{{ ui.state("down", _("down")) }} · {{ ui.when(site.down_since) }}</p>
{{ ui.table([(_("Site"), "cell-title"), (_("Version"), "cell-shrink")], rows) }}
{% endblock %}
```

`accent: blue` in its `config:` gives the panel a calm colour, so red means trouble alone. Each piece, the classes and
the server's side (`ask`, `confirmed`, `refuse`): https://nest-framework.org/docs/guide/admin-panel
