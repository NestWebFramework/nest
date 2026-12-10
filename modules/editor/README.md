<!-- nest:readme -->
# Editor

A small rich text editor for what members write, cleaned on the server.

**Version 0.1.0** · module · works with Nest `>=0.2,<1` · licence MIT

| | |
|---|---|
| package | `nest-editor` |
| name in a manifest | `editor` |
| category | community |
| reference | https://nest-framework.org/docs/reference/modules/editor |

## Using it

In an application's `module.yml`:

```yaml
modules:
  - name: editor
```

Any form's `<textarea data-rich>` becomes the editor once the page includes
`{% include "editor/script.html" %}` (a template does it when `editor_on`); without scripts the
textarea stays plain. On the server, `nest_editor.clean(html)` keeps only paragraphs, breaks,
bold, italic, underline, struck, a heading, lists, a quote and links (http, https, mailto, this
site); show a body with the `rich_text` filter, which also shows plain text bodies as paragraphs.
The letters and the forum use it when the application has it.
