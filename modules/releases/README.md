<!-- nest:readme -->
# What's new

A product's releases as a feed: told by the application itself, read by every site that shows them, with their pictures.

**Version 0.1.0** · module · works with Nest `>=0.5,<1` · licence MIT

| | |
|---|---|
| package | `nest-releases` |
| name in a manifest | `releases` |
| category | content |
| reference | https://nest-framework.org/docs/reference/modules/releases |

## Using it

In an application's `module.yml`:

```yaml
modules:
  - name: releases
    route: /releases
```

## Settings

| setting | kind | default |
|---|---|---|
| `name` | str |  |
| `file` | str | `releases.yml` |
| `pictures` | str | `releases` |
| `own` | str | `first` |
| `publish` | bool | `True` |
| `address` | str |  |
| `sources` | str |  |
| `every_minutes` | int | `10` |
| `picture_origins` | str |  |
| `private_networks` | bool | `False` |

What each does: the reference page, or the admin panel's Settings.
<!-- /nest:readme -->
## How it works

Update the product, and every site that tells of it follows by itself. The module has both ends, and a site uses the one it needs, or both:

- **An application tells** what is new in it: a file, `releases.yml`, and its pictures travel in its own release, and it serves them
  at `/releases.json`. The news is out when the update is really on, never before.
- **A site follows** others: it names their addresses in `sources`. One worker asks each at the start, every `every_minutes`, and
  when an administrator says *Read now*. The site keeps the last good answer and its own copies of the pictures, and shows those.
- **Both**: `/releases.json` is then the whole, the site's own releases and those it follows, for others to follow in turn.

There is no key and no list of who follows: a site that was down catches up by itself.

## Telling

```yaml
modules:
  - name: releases
    config: {name: My Game}      # else the application's title
```

`releases.yml` in the application's folder, its pictures in the folder `releases/` beside it (or `pictures: "module:folder"`, a
folder of a module's static files):

```yaml
releases:
- version: "1.2.0"               # in quotes where it could be read as a number: 1.20
  date: "2026-12-24"
  title: {ro: Târgul de iarnă, en: The winter fair}
  text: {ro: "…", en: "…"}       # plain text; an empty line parts two paragraphs
  url: /blog/winter/             # optional: a page of this site, or an address
  proposals: [12, 40]            # optional: the proposals it carries out, by their numbers where they are shown (the module proposals)
  issues: [7]                    # optional: the problems it mends, by their numbers where they are shown
  pictures:
  - file: 1.2/fair               # fair.webp whole, fair.thumb.webp small (or .png, .jpg)
    caption: {ro: Târgul, en: The fair}
```

A version, a day and a title are needed; a text written once, without languages, is in the site's first. An entry or a picture that
does not hold is left out, with a line in the log at the start and in the admin panel; the application starts all the same. The file
is read again when it changes.

## Following

```yaml
modules:
  - name: releases
    route: /news                 # its own small page; without a route there is none
    config:
      sources: |
        https://game.example/releases.json
        https://other.example | The Other Game
```

`NEST_<APP>__RELEASES__SOURCES` takes the same list, separated by semicolons. What follows `|` is a name instead of the one the
source gives itself. Such a source tells of
that product alone: a release it gives another product's name is left out.

**Sources of one name tell of one product.** Of two tellings of a version, the first listed is shown; `own: first` or `last` places
the site's own file. Versions of different names are different releases, whatever their numbers. So where several addresses tell of
one product, see that they give the same name.

A version its source no longer tells goes, with its pictures. A source that is down, slow, too large, or answers with something else
changes nothing that is shown; the admin panel says since when. Until each source was asked once, and while the site's own file
cannot be read, `/releases.json` answers 503, so that nobody takes what is missing for withdrawn. Do not let two sites follow each
other: a version withdrawn would be told back and forth for ever.

What comes from outside is not trusted: http(s) only, no redirect followed, no private network unless `private_networks` says so,
2 MB and 20 seconds for a feed, 5 MB and 30 seconds for a picture, 500 releases, 12 pictures each. Pictures are taken only from the
source's own origin (or `picture_origins`), known by their content (WebP, PNG, JPEG, still, 16 megapixels at most) and served from
here under a name made of it. Every text is plain text.

The copies are in the workspace, `data/releases/`; a backup of it holds them.

## Showing them

Every template has `releases`:

| | |
|---|---|
| `releases.latest(3)`, `releases.latest(3, "My Game")` | the newest, of every product or of one |
| `releases.all()`, `releases.all("my-game")` | every one, newest first; a product by its name, its key, or its source's address |
| `releases.names()` | `{"my-game": "My Game", …}` |
| `releases.page`, `releases.feed` | their addresses, or none |

A release has `version`, `date`, `title`, `text`, `paragraphs`, `url`, `name`, `key`, `source`, `anchor`, `proposals`, `issues` and `pictures` (`src`,
`thumb`, `caption`), in the reader's language, else in the site's first.

```jinja
{% set shown = releases.latest(3) %}{% include "releases/_list.html" %}
```

An application restyles it with its own `templates/releases/_list.html` or `index.html`. In a page's text: `[releases count="3"
name="My Game"]`. In a theme's region: the block *What's new*. In Python: `nest_releases.of(request).latest(3)`; outside a request
`host.lookup("releases.of", "en").latest(3)`.

## The format

`GET /releases.json`, public, kept five minutes, with an `ETag`:

```json
{"format": 1, "name": "My Game", "releases": [
  {"version": "1.2.0", "date": "2026-12-24", "title": {"en": "The winter fair"}, "text": {"en": "…"},
   "url": "https://game.example/blog/winter/",
   "pictures": [{"src": "https://game.example/…webp", "thumb": "https://game.example/…webp", "caption": {"en": "The fair"}}]}]}
```

Newest first. `text`, `url`, `proposals` and `issues` (lists of numbers) may be missing.
A reader that does not know a field leaves it out. A release of another product than the feed's `name` says its own `name`.
