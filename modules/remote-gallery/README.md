<!-- nest:readme -->
# Photos from another site

Photos from the galleries of another Nest site, shown on any page: those of a place or of one gallery, how many and how they look.

**Version 0.1.0** · module · works with Nest `>=0.5,<1` · licence MIT

| | |
|---|---|
| package | `nest-remote-gallery` |
| name in a manifest | `remote-gallery` |
| category | media |
| reference | https://nest-framework.org/docs/reference/modules/remote-gallery |

## Using it

In an application's `module.yml`:

```yaml
modules:
  - name: remote-gallery
    route: /remote-gallery
```

## Settings

| setting | kind | default |
|---|---|---|
| `sources` | str |  |
| `photos` | int | `8` |
| `look` | str | `grid` |
| `order` | str | `gallery` |

What each does: the reference page, or the admin panel's Settings.
<!-- /nest:readme -->
## Showing photos

The other site needs the gallery module (0.5 or newer); its galleries say which places they show in their
editor. This one needs only the address of its galleries:

```yaml
  - name: remote-gallery
    config:
      sources: https://transilpedia.ro/galerii-foto
      photos: 8
      look: grid          # grid, strip (one row, moved sideways) or feature (the first one large)
```

Then, wherever they are wanted:

| where | how |
|---|---|
| a text (an article, a page) | `[photos place="settlement:33257" n="6" look="strip"]`, or `[photos gallery="feldru"]` |
| a theme's region | the block "Photos from another site" (Admin → Themes → Regions) |
| a template | `{{ photos_from(place="settlement:33257", title=_("Photographs")) }}` |
| a module | `nest.lookup("remote_gallery.photos", {"place": "settlement:33257"})` |

`place` takes several references; `gallery` is the last part of a gallery's address; `order="daily"` shows
others each day; `from="name"` asks another of the `sources`, when several are set.

Nothing is copied: each picture comes from the other site and links to its gallery there. The answer is kept ten
minutes; when the other site does not answer, what was known stays, and a page without photos shows nothing.
