<!-- nest:readme -->
# Proposals

Ideas of the members and design documents of the team: steps with dates, one support a member, reviews, a discussion.

**Version 0.1.0** · module · works with Nest `>=0.5,<1` · licence MIT

| | |
|---|---|
| package | `nest-proposals` |
| name in a manifest | `proposals` |
| category | community |
| reference | https://nest-framework.org/docs/reference/modules/proposals |

## Using it

In an application's `module.yml`:

```yaml
modules:
  - name: proposals
    route: /proposals
```

## Settings

| setting | kind | default |
|---|---|---|
| `under` | str |  |
| `document_kb` | int | `1024` |
| `ideas_per_day` | int | `5` |
| `tags_most` | int | `3` |
| `per_page` | int | `30` |

What each does: the reference page, or the admin panel's Settings.
<!-- /nest:readme -->
A site has **shelves**, one for each game, product or part, written in the application's `module.yml`. On a shelf stand **ideas** (any
member's: a title, a text, tags) and **documents** (the team's: an HTML file or a text; a draft until published, its older versions
still read). Each has its steps with their days, one support a member, reviews with stars where they are asked for, and a discussion.

```yaml
modules:
  - name: track
  - name: proposals
    route: /games
    config: {under: ideas}        # /games/chess/ideas/ (without it: /games/chess/)
proposals:
  shelves:
    - key: chess
      title: {en: Chess, ro: Șah}
      board: chess-ideas          # the forum's board its discussions are on
      group: chess                # optional: the forum's group of that board
      about: What you would like. # optional
      scope: "club:chess"         # optional: the part of the site a role may be held in
      product: Chess              # optional: whose releases mark its proposals
      news: /chess/news/          # optional: the page those releases are shown on
```

**Who sees what.** The board says it, by the forum's own rule (`place.access`, `forum:<board>`): who reads the board reads the ideas, who
writes there proposes, supports and reviews. What one may not see answers 404 and is in no list, count or search. A document may be
opened to anyone, by the team: then a visitor reads the document, its steps and how many support it, never the reviews and the
discussion, nor the versions from before it was opened, so nothing written for fewer is read by more. Two permissions, held everywhere or in a shelf's `scope`:
`proposals.manage` (steps, documents, tags, duplicates, links, polls: no role has it at first, so the administrator) and
`proposals.drafts` (a moderator's). What moderators do to words (hide, report, mute) is the forum's. Every act is in the audit log.

**Steps**: proposed, seen, in discussion, accepted, in the works, released; or "not now", with a reason. Their author and followers are told.
A release that names the proposal (`proposals: [12, 40]` in `releases.yml`, see the releases module) marks it released by itself within a
minute, on that release's day, when the release is of the shelf's `product`. The numbers are the site's own, the same for all shelves.

**The uploaded file** never acts as the site. It is an answer of its own, in a frame: `Content-Security-Policy: sandbox allow-scripts;
default-src 'none'` with only what is inside it, no origin, cookies, network, forms or windows; `frame-ancestors 'self'`, `nosniff`,
never kept by a cache; opened by itself, the browser is sent to its page. The page around it says `frame-src 'self'` itself, so the frame is
not led to another address, whatever else the site lets its pages frame. WebRTC, which no policy stops yet, is taken away by a few lines put
before the file's own (`files.QUIET`), and so are frames inside it. The file is UTF-8 and at most `document_kb`.

**A board there already** with the name of a shelf's is taken over at the first start: its topics become ideas proposed on their own day,
those who thanked the first post support them, and their old addresses lead to the new ones. Nothing is lost.

From other modules: `nest_proposals.erase(request, user_id)` after `nest_forum.erase` (its ideas and reviews with their words, and the support it gave); `of_release(request, shelf, version)`, the proposals a
version brought, for its news (`by`: the account that proposed it, 0 for none here); `readable(request, shelf)`, for a menu. Lookups: `proposals.take` (an idea sent from another site, by its `key`
there; the same key again brings it up to date; one a moderator hid here stays hidden, even withdrawn and sent again; `same_as`, another's key, joins the two) and `proposals.withdraw` (`{prefix, keep}`: those no
longer told there are hidden, their words deleted; `keep_under`, prefixes left alone). Where a release is told of, when `news` is not
one page: answer `proposals.news` (`{request, shelf, version}` → a path). How a day is written: your own `templates/proposals/_say.html`.

**Two accounts made one** (`account.join`): the ideas and reviews of both are the one's that stays. Of two reviews of the same document its own
stays, and the other goes with its words; a support or a review of what is now one's own idea goes too.
