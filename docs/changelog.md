---
title: "Changelog"
description: "What changed in each version of Nest."
---
# Changelog

Nest's version is nest-core's (written once, in `packages/nest-core/pyproject.toml`;
`nest --version` says it). Each module, theme, provider, interface and application keeps
a version of its own, in its `module.yml` and its README; the reference pages show them.
This documentation is for **Nest %NEST_VERSION%**.

## 0.5.10

- **A backup goes back whatever the database there holds (nest-core 0.5.10, deploy/site: nest-site).** On PostgreSQL, `nest restore` opened the
  application first, and production refused while its migrations did not match: into an empty database, or by `nest-site rollback` after a
  release that had changed the tables, the site was left stopped. That is no longer asked while an archive is put back.
- **A new world has ten minutes to be founded (deploy/site: nest-site).** `nest-site create --kind world` writes `HEALTH_WAIT=600` in its
  `.conf`: three minutes could pass on a slower server while a large land was still being made, and the keeper said it had failed. A
  container that keeps falling (five times) is given up on at once, whatever the wait.

## 0.5.9

- **An engine that needs longer to start (nest-core 0.5.9).** `nest serve` gave the engine process (the modules that keep their state in one process) 120 seconds to load
  and listen, whatever it held; a game with a large world could pass it on a slower machine and not start at all. `serve: engine_start` in the
  application's manifest, or `NEST_ENGINE_START`, sets the seconds; 120 as before when neither says. One that is still loading when they are over is told apart from one that failed.

## 0.5.8

- **Bold, slanted and struck words where people talk (nest-core 0.5.8, smileys 0.2.0, hub 0.5.0, messages 0.12.0, forum 0.17.0).** With the new setting `marks`
  (off by default) `*words*` are shown bold, `_words_` slanted and `~words~` struck, as in the messengers people know; the module `smileys` puts a small row
  of buttons over the writing box (`data-marks`), which mark the words chosen, and one for a list. What is kept is the plain text that was typed: no HTML of a member's is
  taken or shown. Lists of rooms, notices and quotes have the words without the marks. `nest.text`: `marked`, `unmarked`, `render_plain(marks=True)`.
- **A forum in parts, each with a page of its own (forum 0.17.0).** A group of boards may name a page of the application's
  (`url`): its boards and topics lead back there, and not to the forum's index. An application may say which boards it needs
  (`forum.kept`): the panel neither archives nor deletes them, and leaves the boards' groups to it. Nothing changes without them.
- **Accounts say when each was last there (auth 0.15.1).** The panel's list shows the last visit, to the hour, in place of the last
  sign-in: people stay signed in for weeks, so that day said little. An account's own page has both.
- **A number told to the site one came from (vouch 0.4.0).** A site members come to from another (a community hub) may tell
  that site how much waits for them, so that its pages show it: the number alone, only for members who said yes to it, and
  only to that site's server (`waits_to` and `waits_from`, off until set; the application answers the lookup `vouch.waits`).
  A member already signed in is led straight to the page meant (`vouch.way`). **vouch has a migration.**
- **A forum moved to another site, step by step (forum 0.16.0).** The setting `moved` says how far: `no`, `new` (topics
  begin at the other site, those here are still answered) or `all` (read only), with a notice and the way there
  (`moved_to`, `moved_title`). A group's private boards go on as they are. It can be set back at any time.
- **A site moved from SQLite to PostgreSQL in one command: `nest-to-postgres` (`deploy/site/`).** It makes the server's
  container if there is none, copies every row and counts them, and puts the site back on its file if anything fails.
- **Search engines get the dates with their time zone (seo 0.2.6); the contact page describes itself (contact 0.6.2).** The
  published and modified times in a page's structured data and Open Graph tags carry `+00:00`. The contact page's
  description is its own introduction, no longer the site's.
- **The keeper's buttons for sites that already run by units of their own: `nest-adopt` (`deploy/site/`).** A server whose
  sites run by hand-written systemd units (`nest-gari.service`) needs nothing moved: `nest-adopt --helper` installs
  nest-site and nest-host there, `nest-adopt gari` writes the site's `.conf` from its unit and a drop-in beside it, and
  the keeper restarts, backs up, upgrades, rolls back and restores it. A start no longer pulls; an upgrade does, and can
  go back. A site that is not healthy afterwards is put back by itself; `--undo` lets it go. Docker from the snap works
  too. (`UNIT=` in a site's `.conf`; memory and cores stay said in its unit.)
- **Photos from another site's galleries, on any page: the new module remote-gallery (0.1.0; gallery 0.5.0).** A gallery
  may say which places its photos show (`settlement:33257`: in its editor, found by name where a module answers
  `places.find`, or at first by the setting `places`), and the gallery module gives them at `/places.json`. A site with
  remote-gallery shows them: `[photos place="settlement:33257" n="8" look="strip"]` in a text, a block in a theme's
  region, `photos_from(place=...)` in a template, or one gallery (`gallery="feldru"`). Nothing is copied: the pictures
  come from the other site and link to their gallery there; the page policy takes pictures from the sources set, and
  when the other site does not answer the page is shown without them. **gallery has a migration.**
- **A gallery's description no longer shows its HTML (gallery 0.4.1).** WordPress's galleries came in with `<p>`, `<br />`
  and links in their descriptions, and the page showed the tags themselves. The page now has the paragraphs, links and
  emphasis (cleaned as a page's body is: nothing that runs), a description written without any gets its paragraphs from
  the blank lines, and search engines, the site's search and the photos' captions get the words alone.
- **Six modules a registry refused now pass its check** (`nest validate --strict`): comments 0.2.5, contact 0.6.1,
  hub 0.4.1, issues 0.5.1, keeper 0.13.1, proposals 0.1.1 reached into the files of other modules. What they need is
  exported by its owner: `nest_media.sniff` (media 0.1.4), `nest_admin.moment` (admin 0.8.4), `nest_chat.ChatBlock`,
  `ChatMessage`, `ChatSign` (chat 0.6.1), `nest_forum.Asking`, `Post`, `Thanks` (forum 0.15.2). contact and issues say
  that they use media; with one older than 0.1.4 they take no pictures, so update it with them.

## 0.5.7

- **A block of the page a theme's page extends (nest-core 0.5.7; on 0.5.0 as 0.5.0.2).** `render(..., fragment=...)`,
  `render_block` and an embedded page find a block in the templates the page extends too: with the themes made over
  another (`morlaca-valley`, `morlaca-heritage`), "Older" in a category's list answered an error in a browser with
  scripts.
- **The site's time zone for a module (nest-core 0.5.7, forum 0.15.1).** `host.timezone`, for what is told by the site's
  clock outside a request. The forum's bell read it from the host's private part, for which a registry refused the
  forum.
- **The language switch links to the page itself (nest-core 0.5.7, base theme 0.2.6; on 0.4.7 as 0.4.7.1).** Where each
  language has its address (`language_urls: prefix`), the switch's links are those addresses (`/en/x/`), no longer
  `/_nest/language?...`, which robots.txt closes: a search engine met two closed addresses on every page. New in
  templates: `language_address("en")`; a link with `hreflang` right after its `href` is left as written. With a cookie's
  languages nothing changes.

## 0.5.6

- **Answers, signs and corrections in the rooms (hub 0.4.0; needs chat 0.6).** What the chat's settings let be done with a message is done in the rooms: a row over the message one taps, points at or reaches by the
  keyboard, a strip over the writing box with the words answered or corrected, the signs under a message and who put them, a menu with one act on each line. Without scripts all of it is on the message's own page;
  `?around=` opens a room at a message, `?answer=` with the strip filled. Every page is told each line as its reader sees it. With those settings off, the pages, the JSON and the events are as they were.
- **A line that changed is seen after a break, whatever comes first (hub 0.4.0).** Each line has a number that grows with its changes: an answer of the site that is older than what the page heard meanwhile changes nothing back, and a page
  that slept draws anew what changed while it did. Nothing moves under a finger that is pressed. Tried in Chromium, in Firefox and as a phone, with late answers and changes in many orders: the page ends as one loaded anew.
- **Messages in groups, by days (hub 0.4.0).** The new setting `grouped`, off by default: what one member writes within five minutes stands under one head, and a line over each day says *Today*, *Yesterday* or *Thursday, 24 December*, in the chat's
  `timezone`.
- **The hub tells the site's bell (hub 0.4.0; migration `hub_0003`).** It answers `bell.rows`, `bell.count` and `bell.seen`: an answer to what one wrote in the rooms, one's name in a message, and one quiet line for the signs since the last look. Only which message it
  is is kept, for 30 days; what is hidden, gone, of somebody blocked or in a room no longer read is neither shown nor counted, and so is a name that a correction took out. The open pages are told, and pass it on as the event `nest:bell`. With the chat's `replies` and `signs` off nothing is kept or said.
- **A line pinned at the head of a room (hub 0.4.0).** `keeping.pin` and `keeping.unpin`: one line in the site's languages, an address of the site it leads to, a day when it goes by itself; a part with the form's fields for the application's own page.
- **The list of rooms with their last words (hub 0.4.0).** With the new setting `last_words` (off by default) each room says who spoke last, what and when, and over the list stands how many are here now, for the rooms its reader reads; `quiet_days` folds those silent for
  so long, until something new is said. Live, without a question for each message, and with as many questions to the database for thirty rooms as for three.
- **Emoji, names and somebody's first words in the rooms (hub 0.4.0; needs nest-core 0.5.6).** Three more settings, off by default. `smileys`: a typed `:)` is shown as an emoji, in what was written before too and in the words quoted, and the box has the button
  of the module `smileys` where the application includes it. `mentions`: a member's name typed whole after an @ is marked and told by the bell, 5 in a message at most, and the names on the page are offered as one types; the forum module finds them (`people.named`), and whoever is told is
  looked for anew: a name that passed to another member tells the one who has it now.
  `first_days`: a mark beside the first message somebody writes, for so many days.
- **A member's card, a beginning, a draft (hub 0.4.0).** Where the application answers `people.page` a name leads to its member's page, whose block `card` is shown over the room. `hub/_top.html` and `hub/_beginning.html` are two more places of an application's own in a room;
  a link there with `?say=` puts its words in the box, after what is there, and nothing is sent by itself. What was written and not sent is in the box again when the page is.
- **All one wrote deleted takes the signs too (hub 0.4.0, chat 0.6.0).** `nest_hub.erase` takes back the signs that member put in the rooms, as the forum does; `nest_chat.service.unsign` does it for the rooms of one prefix.
- **Not to be shown as here (hub 0.4.0).** The hub asks `people.unseen`, hears `people.unseen_changed`, and answers `hub.here`: who has a room open now, on whatever worker, without those who would rather not have it said.
- **First messages without an answer (hub 0.4.0, chat 0.6.0).** `nest_hub.first_words(request)`: members' first messages of the last 7 days that nobody answered, in the rooms this reader looks after, for a page of the team. `nest_chat.service` has `lasts` and
  `first_unanswered`, and counts the unread of all rooms in one question.

- **Answers beside the posts of the forum (forum 0.15.0).** With the new setting `answers` (off by default) *Answer* stands under every post and opens the box where one reads, with the post's words over it; they are
  shown as a quote with its link, also without the `editor` module, and whoever is quoted is told. One typed by hand is shown as a quote only where the post really has, or had when it was answered, those words. Without scripts it is a link. A post that comes live is asked for by each page, with the buttons of whoever reads it; a
  name added by an edit tells the one named; the report is in a menu beside the date. A quote of a post hidden since, or of somebody the reader blocked, shows no words.
- **Signs under the posts of the forum (forum 0.15.0; migration `forum_0013`).** `signs` names those offered, of `like thanks laugh bravo wonder` (empty by default: the thanks, as they were); `signs_per_minute` is the limit. One a member,
  never under one's own post; numbers for whoever reads, names for members alone. The thanks given before stay a number, without names, and so does the support of a topic.
- **Whom a member blocked, in the forum (forum 0.15.0).** Where the application answers `people.blocked`, their posts are folded, they give no notices, and are neither counted nor named under a post, for whom blocked them alone.
- **The forum tells the site's bell (forum 0.15.0; migration `forum_0014`).** It answers `bell.rows`, `bell.count` and `bell.seen` from its notices: a reply or a new topic one follows, a quote, one's name, a step of what a topic is about. Each row
  is made as it is shown, for whoever reads: what is hidden, gone, of somebody blocked or on a board they may not read now is not there and is not counted, and the words quoted are not kept. Seen in the bell is seen on the forum's page, and the
  other way round. With `signs`, one quiet row says how many were put yesterday; for it the forum keeps when a sign was put (in the member's copy of their data too).
- **Emoji in the forum (forum 0.15.0; needs nest-core 0.5.6).** With the new setting `smileys` (off by default) a typed `:)` is shown as an emoji in the posts, also those written before, in the words quoted, the search and the bell; what is kept, titles,
  names and links stay as typed. One to three emoji alone stand larger. The writing boxes have the button of the module `smileys` where the application includes it.
- **Names in the posts (forum 0.15.0).** With the new setting `mentions` (off by default) a name typed whole after an @ is marked, a little more for whose it is: 5 members at most in one post, 10 told by one post and its edits. The name of somebody who may
  not read the board stays as typed. Any module may find the names in its own texts by asking `people.named`: `{"texts": [...]}` → where each stands and whose it is.
- **Classes to draw the posts by (forum 0.15.0).** With `answers`, a post, a quote and the strip over the box say whose they are (`forum-tone-0` to `7`, `data-ink`), and a post whether it opened the topic, is one's own or is being answered. The list is in the README; nothing
  looks otherwise by them.

- **Answers in conversations of two (messages 0.11.0; migration `messages_0009`).** With `pairs`, the new setting `replies` (off by default) lets a message answer
  another of the same conversation: the arrow beside it, what is answered above the writing box, its first words over the answer. Only its number is kept: the words
  are read at each showing from the reader's own copy, so one deleted there or hidden by a moderator says *This message is not here any more*. One message alone may
  be deleted from one's own copy; the other keeps theirs. It works without scripts, and on a phone nothing pressed takes the focus from the writing box. With the
  setting off, and for letters, nothing is changed.
- **Conversations of two in groups, by days, with emoji (messages 0.11.0; needs nest-core 0.5.6).** Two more settings with `pairs`, both off by default. `grouped`: what one writes within 5 minutes stands under one
  name and hour, and a line over each day says *Today*, *Yesterday* or *Thursday, 24 December*, in the site's zone, the same from the server and live. Bubbles, one's own on the right, coloured by CSS variables (the README
  lists them, and the classes). `smileys`: a typed `:)` is shown as an emoji, also in what was written before and in the words repeated from it; the writing boxes have the button of the module `smileys` where
  the application includes it. In Romanian the conversations of two say *Raportează* for reporting; the letters keep their words.
- **Answers, reactions, one's own message corrected or deleted in the chat (chat 0.6.0; migration `chat_0004`).** All off by default: `replies`, `signs` with `first_signs` and `signs_per_minute`,
  `edit_minutes`, `delete_own`; with them off the pages, the answers and the events are as before. An answer keeps no copy of what it quotes: it is read at each
  showing, and one deleted, hidden, past its days or of somebody blocked shows no words. One sign for each member under a message, never one's own; numbers and names are without
  whom the reader blocked. A correction keeps the first wording for whoever judges a report. A message deleted by its writer leaves an empty row until the room's days are over, so that its
  number is not given again. A muted member does none of it, and may still delete what is theirs. `nest_chat.view` gives a page's lines as its reader sees them, in a
  few queries however long it is; `nest_chat.acts` does the acts; who shows the rooms answers `chat.changed` and `chat.gone`. The chat's own page does it all in plain forms.
- **Whom one blocked in the chat, for the other modules (chat 0.6.0).** With the new setting `tell_blocked` (off by default) the chat answers `people.blocked`: with the forum or the meetings in the same application, whom one blocked in the chat is
  blocked there too. Only speakers that are accounts (`u7`) are told.
- **A report keeps the words it was made about (chat 0.6.0).** Until it is judged, 30 days at most. The chat's own address for reports answers 404 for a message of a room one may not read.

- **smileys 0.1.0 (new): typed faces as emoji.** `:)` becomes 🙂 in a `<textarea data-smileys>` as one writes (Backspace gives back what was typed), and a button beside
  it has the usual forty. Characters alone, drawn by the reader's device: nothing fetched, nothing kept. `nest.text` says the same of what is shown, with the module or without it: `smileys`, `smileys_html`,
  `only_emoji`, `clip` (a text cut without breaking an emoji), and `render_plain(..., faces=True)`, off by default.

- **Meetings (new module: meetings 0.1.0).** The next meeting of a site's members: a name and two lines in each language, a day and an hour in the site's own time, how long, an address of the
  site where it is held. Members say that they come and take it back whenever they like; whoever does is told by the bell when it begins, and when it is called off; who comes is deleted the day after. Without a word from the application members see and
  administrators make; it may name audiences (`meetings.audiences`), say who reads each (`place.access`, `meetings:<key>`) and give `meetings.manage` in a part of the site. A visitor who may see one is told its name, day
  and hour alone. For another page: `meetings.next()`, `nest_meetings.next_of`, the lookup `meetings.next`. A site that does not include it changes in nothing.
- **What a member is told of, asked of all modules.** The shapes of `bell.rows`, `bell.count` and `bell.seen`, and of `people.blocked` (an account's number → the accounts it blocked), are in the README of meetings.

- **The first message on a phone (hub 0.3.1).** With the keyboard up, the tap on *Send* took the focus from the writing box; where the application's
  look then moves the page (a menu that comes back as the keyboard goes), the tap fell beside the button: nothing was sent, and only a second
  one did. The box keeps the focus now, and the keyboard stays for the next message.
- **A message that was there no longer goes from the page (hub 0.3.1).** The script asks what the room holds when it connects and when a phone wakes. A message sent or heard while that answer was on its
  way was not in it, and was taken off the page until the next load. After a long time away, one's own message written before the page
  caught up hid that others were missing in between; the page begins again from the latest now, with *Older messages* above.
- **An answer that is not the site's (hub 0.3.1, messages 0.10.1).** A page put before the site (a proxy's check) was taken for "sent" and the words were gone; an error while the
  site starts again sent the form a second time and could end on an error page. Both say now that it was not sent, and the words stay.

- **A new key, and the devices the old one let in (keys 0.9.0).** Beside a new key that replaced another, the account's page offers to sign out every other
  device, where there is one; only when pressed, and the key stays shown. `cheie/noua.json` also answers `others`; `dispozitive/iesire-toate.json`
  is the signing out for a page's script. Nothing is offered with the first key.
- **A live page ends with its sign-in (auth 0.15.0).** An event stream went on telling a device signed out from elsewhere what happened in the account, for as
  long as the page stayed open. It is closed now within ten seconds, in every process.
- **The panel's own step on a site whose team is there already (auth 0.15.0, keys 0.9.0, forum 0.14.0, content 0.3.4, vouch 0.3.0).** `panel_step` may be turned on without
  locking anybody out. `panel_first_days` (0, off): helpers with nothing but a key set their first way in so many days, from the devices they were
  signed in on as it began. Afterwards an administrator makes them a link on the account's page (*The way into the panel*), which signs nobody in; *They lost
  their device* signs an account out everywhere, ends its passkeys and its panel's password, and gives such a link. *The team* marks who has no way in.
- **What was set before the role opens nothing of it (auth 0.15.0, keys 0.9.0; migration `auth_0014`).** With `panel_step`, a passkey set before an account had a role that gives rights signs in, but is no way into the panel:
  whoever had a member's key could have set one. Any role given, changed or taken away on the accounts' pages shuts the panel on the account's sessions, as `entrust` did. The account's page lists the passkeys, with
  *Take this device off* beside each; one's own are on `<auth>/panel`, with the panel open. `nest auth set-password` ends the passkeys too. A module that keeps ways in answers `auth.passkeys` and `auth.passkey_end`.
- **The panel's hours over while writing (auth 0.15.0).** A form sent then said one line in English. It says now that it was not done and shows what was written, to copy, or leads to the step and back; the step is asked in the
  language the panel is read in. Wrong passwords of the panel are counted for each device, and for the whole account with a larger limit.
- **A right that rests says so (auth, forum).** With `panel_leads` (off by default): `CurrentUser.sleeps(...)`, `refusal`, `to_the_step` and `by_browser`: outside the panel, a page or a form that needs a role whose
  step was not taken on this device leads to it and back, instead of a 403; a script still reads 403. The notice is `auth/asleep.html`; the forum shows it to its
  moderators alone. An account from a keeper is told to come in from there again. Nothing changes for members, nor where `panel_step` is off.
- **Keys and roles (keys 0.9.0).** Where the panel has its step, an account with a role and no email makes and gets a key like any other, for the key opens nothing of
  the role. `?next=` at `<route>/` and with the key goes on to the panel or its step, nowhere else. The lookup `keys.sign_in` says where members come in. A site with its own
  `keys/account.html` should take over the lines with `asleep` and `may_add`.
- **Why a role is not told (vouch 0.3.0).** `kept` is now `asleep`, no longer `key`, for a session opened by a key where the panel has its step; the page that asks links to the step.
- **Rooms made while the site runs (hub 0.3.0).** An application with a page of its own for it may make rooms in a space that has a `key`, rename, move, close and
  open them again (`nest_hub.keeping`), without a new version of the site; the hub adds no page, and a site that calls none of it stays as it was. The hub asks
  nobody's rights there: the application does, and it goes on deciding who reads each room (`place.access`), told by the lookup `hub.place` which
  space a room is in and whether it is the team's, which is chosen as it is made and never changed. A closed room stays for `keep_days` more, marked so, and is written in by nobody,
  by any road; then it is gone, and its address is never another's. A room `keep: true` and the last open one in which a space's members write are never closed.
  Settings: `title_most`, `about_most`, `rooms_most`. Migration `hub_0002`.
- **A room's name with its space's (hub).** Where each space is apart, the last messages, the reports and the browser's tab say "The club · General talk";
  `hub.latest` gives `space` and `called`. A visitor's open page of a room they may no longer read is closed too.
- **The copy of an account's data names only the rooms it may read (hub).** It had the address of every room there was at the member's first visit, the team's too.
- **A helper on one site is a helper on the other (vouch 0.2.0, auth 0.14.0).** Two sites that know each other's members may now agree on their helpers too, off until
  both say so. The one asked says which of its roles it tells, to whom and by which word (`roles_to`); the one that asked says in which part of it such a
  word is a role, and which it takes (`roles_from`): never the administrator's, never one everywhere, and only where the panel asks a step of its own.
  The member reads it before they go; it is told only from a session that could open the panel there. From then on the role follows the other site, asked
  server to server as the panel is opened and every few minutes: taken away there, it is gone here at the next asking and the open panel shuts. When
  that site does not answer, the role holds an hour, then rests until it does. All of it is in the audit log. An account that has anything else here (a role
  given by hand, an email, another site's word) takes a site's first word only with the panel open on that device, so that a way into the panel set for one
  role never opens another's; and an account with such a role is made one with another only with the panel open.
- **A role knows who gave it (auth).** `Grant.source`, `source_name` and `until` (migration `auth_0013`); `entrust_from` and `told_by` beside `entrust` and `held_by`,
  which changes only what was given by hand; `CurrentUser.resting`; the lookup `auth.roles_asked`. `roles_by_hand` names the only
  roles the accounts' pages give, for a site whose others come another way. A sign-in that is the panel's step already asks the other site first.
- **Going to another site (vouch).** `GET <route>/role` is the address the other site's server asks (404 until `roles_to` names a site); the lookup `vouch.roles`
  tells who has a role by another site's word, and since when that site is silent; `vouch.ways` where a member goes from here (a helper by the way that tells
  their role). `vouch.refused` is asked for `/role` too, in any process. An own `ask.html` keeps working: without the new hidden field
  `role` no role is told.

## 0.5.5

- **One account for who looks after the site (vouch).** Where the panel asks a step of its own (auth's `panel_step`), an administrator or a
  helper may link their account on another site, signed in and with the panel open on that device, and come in by it from then on: as any member,
  their rights asleep until the step. Without `panel_step` it stays as it was (their own sign-in alone); a staff account never comes in so.
- **What another site does not learn (vouch).** The question before going there speaks of an email address and a password only to a member
  whose account has them.
- **A board's name in the page's language (forum).** A site's catalog may give a board's name and line in another language, by the words they
  are written in: `"board@Our history": "Istoria noastră"`. Without it they show as they are written, as before.
- **What a deleted account leaves (auth 0.13.0, forum 0.13.0, chat 0.5.0, keys 0.8.0, content 0.3.3, proposals, track).** Every module with rows of an
  account's now answers `account.forget` for all of them: in the forum the votes, the thanks and support, the topics and boards followed, the notices, what was
  read, the reports sent (one nobody judged yet stays, without who sent it), the choices, the mutes; the chat answers it by itself (blocks, mutes,
  reports sent); keys lets go of the passkeys and of the number on an invitation whoever removes the account; content keeps an editor's pages without
  the account behind them; what a moderator or an administrator gave others holds, given by nobody. `nest_forum.erase` (all a member wrote) takes the
  first of these too, `nest_proposals.erase` the support, and a topic others wrote in is no longer found by the title it had. A review goes with its
  words. `tests/test_account_rows.py` has the answer for every column that holds an account's number, and fails for a new one without.
- **Kept for a time, then gone, whoever comes or not.** Once a day: the sessions that ended (until now deleted only as their member signed in again), the links
  for a password, the marks of the failed sign-ins and the hand-offs, the names held; in the forum and the chat the mutes that ended, with their
  reasons; in keys the passkey ceremonies nobody finished; in vouch the notes used.
- **A copy of an account's data, for whoever asks for theirs (auth 0.13.0).** On the account's page in the panel, for an administrator alone, and in the audit
  log (`auth.copy`): one JSON file with the account, its devices, what was decided about it, and each module's part (`account.export`), which the
  forum, the chat, the hub, the messages between two, track, content and keys give now too. Of what others wrote about the member it says at most that they did.
- **A topic's status is a right of its own (forum 0.13.0): `forum.status`**, the moderators' by default as before, so a site may leave it to others
  than those who judge what is written. The words of a thing no member wrote (another module's) are not reported: that module's page hides it.
- **Private messages reported, by rank (messages 0.10.0).** Where auth's `judge_by_rank` is on, what is about somebody above a moderator is neither
  shown to them nor counted, and the administrators read all of it, theirs too: no report is without a reader. Each report is a card of its own, which holds on a
  tablet and with large letters.
- **Two accounts made one, with contact (0.5.0).** The letters signed with either go on with the account that stays. The longest a moderator may
  stop somebody (`stop_most_days`) is counted over both numbers (`accounts_behind`), so joining begins no new row.
- **Two accounts made one, with track, proposals and the reports shown.** `account.join` is answered by track and proposals too: one support and one
  review a member (the kept account's stays), none of one's own idea, the ideas and the steps under the account that stays; and in issues the
  member's own notes take its name. `move_rows` takes several columns as `beside`, for a row there is one of for each pair. The icon stands beside
  a member's name in proposals too, never beside a name another site sent.
- **Three faults of the forum's addresses (forum 0.12.0).** An ordinary form sent to an address that takes data (`/api/…`, `/push`; issues and
  keys had the same) is refused, 400, where it failed with a 500. The moderators' addresses (merge, move, hide, status, a post's history) answer
  who is no moderator the same for a topic hidden or in a board they do not read as for one that is not there. `posts_per_minute` is counted as the
  post is written, so many sent at once do not pass it together, on another module's pages too.
- **Steps and support: the new module track (0.1.0), and discussions on another module's pages (forum 0.12.0).** track keeps, for the modules that
  show proposals or problems, the dated steps of each, one support a member, tags, and duplicates joined, whose supporters count once. A
  module may own a board of the forum (`nest_forum.talk`): its topics are the discussions under that module's things, shown on its pages, with the
  forum's reports, mutes, notices and search; the forum's index does not list the board, and every link to a post leads to the module's
  page (`forum.home`). Followers are told of a step (migrations `track_0001`, `forum_0012`). Its style sheet has what such modules draw alike:
  the list with its filters, the steps, a page in two columns. Nothing changes for the other boards.
- **Ideas and design documents: the new module proposals (0.1.0).** Shelves (one for each game, product or part) with the members' ideas and
  the team's documents (an uploaded HTML file or a text, drafts until published, older versions kept), their dated steps from proposed to
  released, one support a member, reviews with stars, a discussion (the forum's), tags, links, duplicates joined, a list and a board. An
  uploaded file is shown in a closed frame by an answer of its own that can do nothing as the site. A release may name the proposals it
  carries out (`proposals: [12, 40]`, releases): they are marked released by themselves. It may name the problems it mends too (`issues: [7]`),
  for whoever shows those; a reader that does not know the fields leaves them out. A forum board of a shelf's name is taken over with its topics
  (migration `proposals_0001`).
- **The writer says who may see a report (issues 0.5.0).** Off by default (`writer_choice`). The form takes a short title and asks: the
  team alone, or the other members too. An admin reads the second kind first, then shows it with its text, or keeps it private with a word
  to its writer, who may make it private again at any time. A kind in `private_kinds` (`abuse`) is never offered it. Reports keep the day
  of each step, the version they were found in can be corrected, and *Will not be changed* says why. Migration `issues_0004`.
- **A site tells another of the reports it shows (issues 0.5.0, vouch, releases).** `feed_to` names one site this one vouches to, which reads
  `<route>/_feed/v1`: titles, states, versions, days, the answers to everyone, a text with its writer's yes; nothing of who wrote it. For
  that, vouch signs what one server asks another (`vouch.call`, `vouch.caller`), and releases' careful GET takes more headers.
- **An offer to install, placed by the page (pwa 0.3.0).** `{% include "pwa/offer.html" %}` with a `label`: one button where the browser
  installs by itself, the two steps on an iPhone or from the browser's menu elsewhere; not shown inside the installed app.
- **A name given up is held (auth, `hold_names_days`, 0 by default).** Where names are unique, the one a member changes for another is
  nobody else's for so many days; they may take it back; the last five are held. **`reports.waiting`**: the chat, the forum and the messages say
  which reports about a member are not judged yet, for an application that lets no one leave before that.
- **An icon for each member, by itself: the new module avatars (0.1.0; auth 0.12.6, hub 0.1.0, forum 0.11.5).** A stitched motif, white on a
  colour, drawn at random the first time it is needed and kept: nothing of the member is in it. The database refuses the same motif to two;
  one that could be taken for another's of the same colour is refused too. A member may take another a few times a day, the team may give
  one (`avatars.change`, in the audit log), and what was given up is nobody's for half a year. It is drawn in the page, beside the names in the hub's rooms, among who is here,
  in live messages and in the forum. Any module may answer `people.icons` instead; `nest_auth.icons_of` asks for all the members of a page
  at once and `auth/icon.html` draws one. Without an answer the pages show the letter, or nothing, as before.
- **Tried on conversations and accounts, and closed (auth 0.12.6, messages 0.10.0, vouch 0.1.0).** Where names are unique, one that reads like
  another's is taken too: letters and digits alone are compared, without accents, so "Stefan", "Ana-Maria" and "Ana Maria." are not free beside "Ștefan" and
  "Ana Maria"; a letter or digit of another alphabet among Latin ones is refused. Names already given stay. A message hidden by a
  moderator is shown neither by the page that reports it nor beside another reported. What was written to or by an account in the moment it went is deleted
  within hours. A note of another site that comes to a browser it is not for is good no more.
- **Conversations of two (messages 0.10.0, `pairs`, off by default).** One for each two members, whoever begins, with a copy for each: deleting
  one's own leaves the other's, and what is in nobody's copy is gone. A member says who may write to them (anyone, those the application says they
  have something in common with, nobody) and blocks; one refused reads the same words whatever the reason. A report shows the moderators one
  message, and around it only those its writer ticks. No text in the live channel, the audit log or a failure's words. Migration
  `messages_0007`, `messages_0008`. The hub and the forum lead to it from a member's name (`people.write`). auth: `find_named`, a member by name
  whatever the case, and `find_person(..., email=False)`.
- **Two accounts of one person made one (auth 0.12.6, vouch 0.1.0).** One who came in from two sites and made an account from each opens *I have
  another account here*, shows the other by its site, and after a page that names both and asks once more has one. What the other wrote,
  followed and read, its reports, votes and sites go on with the one that stays; a mute or a block of either holds; its sessions end. One
  vote a member, no thanks to oneself. The name left is held 180 days for its owner (migration `auth_0011`), and `name_taken` counts it. An account
  with a role or suspended is refused. Each module moves its own rows by answering `account.join`, all in one transaction: the chat, the hub, the forum, the keys,
  the messages, the comments (0.2.4), the issues, the icons, track and proposals do. nest-core: `gather(..., strict=True)` raises what an answer raises, and `answering(name)` names the modules that answer.
- **A contact form programs do not get through, with no outside service (contact 0.6.0).** With `check` the visitor's browser does a
  second or so of work by itself (a proof of work of our own, in a worker), nothing to solve; those without scripts answer a question of
  the site's (`check_questions`). A form is good for one message. One with something unusual about it waits in the panel, *To check*, with why in
  plain words, and is mailed only once somebody says it is all right. `mail_most_a_day` limits the mails in 24 hours for the whole site,
  whatever comes at once; the panel says how many were not mailed (migration `contact_0004`). All off by default. A theme with a form
  of its own includes `contact/_check.html`.
  For every site: the same words sent again with an email added, signed or on another subject are a message of their own; a `www.` link counts once;
  an email field takes one address; the panel says when the mail server did not take a message.

- **The panel opened apart, and whom one may judge (auth 0.13.0, admin 0.8.3, keys 0.8.0, hub 0.2.0, chat 0.5.0, forum 0.13.0).** With `panel_step` an account's
  roles give their rights on a device only after a passkey or the password there (`<auth>/panel`), for `panel_hours`; until then no road takes
  them: pages, JSON, live pages, the moderation in rooms and forum (migration `auth_0012`). A page of the panel that is not a helper's is not found. `judge_by_rank` keeps a moderator from judging one of a
  higher role, or themselves; `stop_most_days` limits how long one without `auth.stop_longer` keeps somebody from writing, repeats counted.
  `entrust` gives an account its roles and takes them, with everything they opened. The keys module can be for the panel alone (`panel_only`). An
  application may have one page for all reports (`reports.open`) and say whose names carry the team's mark (`place.team`). All off by default.

- **Doors tried on the team's pages, and closed (auth 0.13.0, contact 0.5.0, forum 0.13.0, nest-core).** `audit.may_not` lets an application keep an act that
  judges from one for whom the thing does not wait (a report passed to a higher step), on every road. The account page's password form is gone
  for an account with no email, whose only password is the panel's: it was a second place to guess it. A moderator's changes to a poll and to another's
  post are logged with the part of the site they are in. The contact form takes one address and nothing else (no name, list or unseen character), the
  panel's link to it adds nothing hidden, its hourly limit counts an IPv6 network as one place, the mail says whether a name is an account's, and an odd stamp or a number
  too large is refused instead of an error. The log of a mail that was refused no longer names whom it was for.

- **A contact form for several teams (contact 0.5.0).** Each subject may have its own address (`topic_addresses`; the others go to
  `forward_to`), may belong to a part of the site (`topic_scopes`: read by who holds `contact.manage` there) or be private
  (`private_topics`: read only with the new right `contact.private`). With `member_name` a signed-in member is asked whether to sign
  with their name; what they signed goes with their account and is in what they download (migration `contact_0003`). The page says how
  long a message is kept when it is not a year, old messages are deleted once a day even where nobody writes any more, the
  keyed hash of the address one came from after two days, and a form sent back too soon may be sent again without a new wait. Without these settings the form is as it was.
- **A migration on SQLite no longer deletes what hangs from the table it changes (the db interface).** SQLite changes a table by making it
  anew, and dropping the old one with the foreign keys on deleted every row that pointed at it: `forum_0010` would have emptied a forum
  of its topics. The foreign keys are off while a module's migrations run, and on again after.
- **Doors tried and closed (forum 0.11.5, releases 0.1.0, nest-core).** A member kept from writing no longer
  supports a topic by the thanks to its opening post, nor changes a poll. Every act on what one may not read answers as for what is not
  there. A visitor's open page of a topic closes when it moves where they may not read. An address with a number no row has is not found,
  and a family of live topics asked for whole is refused; both were errors. A source of releases keeps no more pictures once the disk is
  nearly full, and one given a name in the setting tells of that product alone.
- **Who may read each place, said once by the application (auth 0.12.6, hub 0.1.0, forum 0.11.5, chat 0.4.0).** An application that answers
  `place.access` decides who reads, writes and moderates each room and each public board, for every road to it: pages, lists, counts, search,
  latest, notices, mail, live pages, JSON. What one may not read is not found, and is told nowhere. Each place says who reads it, beside its
  name and where one writes. A role held in a part of the site (`club:chess`) moderates there alone, and its mutes hold there alone (migrations
  `chat_0003`, `forum_0011`). `place.changed` closes the open pages of a member who may read less. No topic moves where more would read it. The
  hub has its own page of reports. Nothing changes without an answer.
- **Polls one sees (forum 0.11.5).** *Poll* beside *New topic*; a last day; the topics with a poll marked in the lists; one's own
  choice marked; a member kept from writing does not vote; two votes sent at once are one. `community.open_polls` and `forum/_poll.html` put one on an application's page.
  *1 vote*, not *1 votes*. The latest topics and the posts found carry their group's colour (`forum-c-<colour>`).
- **An address with a last slash too many keeps its language (nest-core).** `/en/forum/t/3/` led to the page in the default language.
- **A space of rooms with a world of its own (hub).** `apart: true` on a space: beside its rooms the other spaces apart are not listed.
- **A page's live connection ended by its owner (nest-core).** What `connect` is given to send with has `close()`; a module asks `host.answered(name)`.
- **What is new, told once and shown everywhere by itself: the new module releases (0.1.0).** An application keeps its releases in a
  file (`releases.yml`, with their pictures) and serves them at `/releases.json`: the news is out when the update is. A site names the
  addresses it follows; one worker asks each every few minutes, and the site shows its own copies, pictures too, so a source that is
  slow, wrong or gone changes nothing. A site may do both and serve the whole for others to follow. A small page, a partial, a
  shortcode and a block for a theme's region; in the admin panel, when each source was last read well, and *Read now*.
- **A file any cache may keep gives no cookie (nest-core).** An answer that says `Cache-Control: public` (a feed, a picture, a stored
  file) no longer sets the form token's cookie, which kept proxies from caching it. The releases' pictures have one address in every
  language.
- **A community's rooms: the new module hub (0.1.0), over the chat (0.4.0).** The application writes its spaces and rooms in its
  own `module.yml` (`hub:`): who reads each (members, or everyone), who writes (everyone, or the team). The hub has the list of
  rooms with what each member has not read, a room with its older messages, who is here (in memory only), a message's menu
  (report, block; for moderators hide and mute) and the members one blocked. All of it works without scripts; with them,
  messages come live, one's own is shown at once (and says so if it did not go, with a way to send it again), and each page is sent only what its reader may see: nothing of whom they blocked, and a hidden message
  goes at once. Several workers need `nest.pubsub` for that. Rooms keep 90 days. For the chat: its route is optional, a
  policy may say how long its rooms keep their messages (`keep_days`), other modules hear `chat.said`, `chat.judged` and
  `chat.blocked`, and the service has `message`, `unread`, `tidy`, `erase` and `forget`. Nothing changes for who uses it already.
- **Signing in from another site (vouch 0.1.0, new; keys 0.7.8).** One Nest site vouches for its signed-in member to another:
  a page says what the other site learns (that they have an account) and what it does not, and at their yes a signed note, good
  once and for a minute, signs them in there. No email, password, name or role is told; the number they are known by means nothing
  anywhere else. The first time they choose the name others see; an account may be linked to several sites, and one taken off
  unless it is the last way in. One new from a second site who has a name already says so on the page of the name, shows it by the
  first site, and after a question both open the one account. Both ends are the same module, off until configured. The keys
  module's cleanup leaves the accounts another module gives a way back in (`keys.kept`) as it does those with a passkey.
- **Everything a member wrote in the forum, deleted (forum 0.11.5).** `nest_forum.erase(request, user_id)` for a page where members
  delete what they wrote: their posts, those posts' earlier versions and pictures, the topics nobody else wrote in. A topic with
  others' replies keeps them, without its title and its author.
- **Boards in groups, topics with supporters (forum 0.11.5).** The application writes its boards' groups, each with a colour
  (`forum: {groups: [...]}`): the index shows them so, a board's pages say which group they are in, and `service.boards` and
  `service.latest_topics` take a `group`. A board may let members support its topics, once each (the thanks to the opening post),
  and be ordered by it, and may have a line above the form for a new topic. Statuses are shown among the latest topics too, may be
  translated by the application, and stay chosen from page to page. Migration `forum_0010`. Nothing changes until set.
- **Rooms of the team's own (hub 0.1.0, chat 0.4.0).** `read: staff` in a room: only those with the new permission `hub.team`
  read and write there; for the others there is no such room, nor its reported messages on the *Chat* page (a policy's `judges`).
- **Small marks beside members' names (auth 0.12.6, hub 0.1.0, forum 0.11.5).** The application answers `people.marks` for all the
  members of a page at once, with a text for screen readers and a colour's name; `nest_auth.marks_beside` asks it.
- **For a site's own pages (content 0.3.3, forum 0.11.5).** Both modules' manifests export their `service` (the forum its `moderation` too),
  as the chat's does: an application's own module may read the latest topics or put its first pages in place.
- **Where members sign in (auth 0.12.6).** The setting `sign_in`: a page of the site a visitor is sent to when one needs an account,
  for sites whose members come in from another site or with a key. The admin panel keeps the module's own sign-in page.
- **A name nobody can pass for (auth 0.12.6, forum 0.11.5).** Where names are unique, one that only looks like another's ("llie" and
  "Ilie", a whole name in look-alike letters of Cyrillic or Greek) is taken too, and a kept word is kept however it is written
  ("Adm1n", "A d m i n"). A letter carries two marks at most. Of two members taking one name in the same moment, one has it:
  `rename_alone(db, user_id, name)`. The names accounts already have stay.
- **A page's live connection ends with its sign-in (hub 0.1.0).** Within a minute of signing out, there or from another device; a
  member has twenty live pages at most. A topic named several times on one connection is followed once.
- **How a site runs, changed with an upgrade (deploy/site: nest-site, nest-host).** `nest-site retag SITE TAG` takes `MEMORY=4g`,
  `CPUS=3`, `NEST_ENGINE_MIRRORS=2`, `NEST_WORKERS=3`: applied in the upgrade's own restart; if the release does not hold, the
  old one starts again with the old values. nest-host's retag takes `memory`, `cpus` and `env` as `/resources` does (only where
  ALLOW names `resources`), and refuses them when its nest-site is from before this. `GET /v1/sites/SITE` says how a site runs:
  its memory (used, and at most), cores, mirrors and web workers, as set and as its container runs with them, and no other
  value of its environment. A bad value among several now changes nothing. Update both scripts together.
- **Nobody judges their own case (auth 0.12.5, chat 0.3.4, comments 0.2.3, forum 0.11.4, issues 0.4.3, messages 0.9.6).** Where the application says so, whoever wrote a thing, or an
  account linked to theirs, gives no verdict on it from the panel (`act`'s `judges`, `auth.may_not_judge`); a report another module files says
  whom it is about in its context (`author_account`), never taken from the page's own form.
- **A password set by a link ends the account's passkeys (auth 0.12.5, keys 0.7.7),** as it already ended its sessions.
- **No old copy in place of a page (pwa 0.2.1).** A page kept for reading offline before signing in is dropped once the
  same address answers with a private one; before, a slow or failed answer showed it again, days old.

## 0.5.4

- **An audit log nobody can change (auth 0.12.4, admin 0.8.2, keys 0.7.6).** Each act of the panel is written before it is done;
  one refused or broken off says so. The database refuses to change or delete a row, and each start checks its guard.
  The log keeps no email: names are looked up when it is shown, and what a member wrote is erased with the account. Its
  page finds acts by who, what, to whom and when, and gives a CSV file. New setting `audit_reasons` (off): every act asks
  why. For modules: `act`, `record`, `keep`, `copy_in`, `erase_words`, `ui.why()`, `ui.judged()` (docs: The audit log).
  Migration `auth_0010` cleans the old rows once and cannot give back what it cleaned: take a backup, and stop the old
  version before migrating.
- **What moderators do is in the log (chat 0.3.3, messages 0.9.5, comments 0.2.2, forum 0.11.3, issues 0.4.2, contact 0.4.2, rating 0.2.2,
  content 0.3.2, seo 0.2.5),** with a reason where the site asks for one. Only a chat message that somebody reported can be judged
  from the panel. An act on something that is gone answers 404.
- **Staff accounts (auth 0.12.4, keys 0.7.6).** Accounts for the panel's work alone: the team page lists who has rights, a new
  account gets a link that sets its password once, its sessions end sooner, and it has no key. Suspended, it is signed
  out at once. An account's number is never given again (migration `auth_0009`). Roles and rights is read first; its
  ticks open for a change, which asks why.
- **A menu laid out by the application (nest-core 0.5.4, admin 0.8.2).** `application.admin_menu` may be made of `links`, each to several
  modules' pages, with `for`, `permission`, `phone` and `tab`; the tabs, the breadcrumb and the phone's bar follow it.
  Without `links` nothing changes.
- **Faster pages and sounder moves (nest-core 0.5.4).** The panel's Modules page reads the manifests and versions once. A
  SQLite database copied into PostgreSQL keeps the last number given and the tables' own triggers. A worker lets an idle
  connection to the engine go before the engine closes it.

## 0.5.3

- **Roles that cannot raise themselves (auth 0.12.3).** Only an administrator acts on an account whose roles they do not
  cover (held everywhere or in a scope: `covers_account`), gives or takes a role above their own, or changes their own
  roles. A role that gives no right (an invitation's) no longer stops anybody. New settings: `admin_only_permissions`
  names what no other role may hold, whatever the matrix says; `revokes`, beside `grants`, takes a module's default
  permission away from a role. Both are empty unless a site fills them.
- **A key does not open the admin panel (auth 0.12.3, keys 0.7.5).** A session remembers that the account's key alone
  opened it (migration `auth_0008`; device sessions made before count as a key's). For an account with a role that gives
  rights such a session does not reach the panel, unless the key is its only way in: then the panel asks for another.
  Such an account gets no new key, may stop the one it has, and is left alone by the clean-up and by the deletion of
  one's own account. Keys made in the panel and invitations are in the audit log, without the code.
- **The panel's Settings have a permission of their own (admin 0.8.1),** `panel.settings`, held by the roles the modules
  already let in. Saving writes only what was changed, and each change is in the audit log (a secret's without its value).
- **A module may say that it only goes up (admin 0.8.1):** `db: {only_up: true}`; the panel then neither migrates it down
  nor puts an older version of it nor uninstalls it. auth says so; the command line still may.
- **Settings are saved safely (nest-core 0.5.3).** A text with any kind of line end is refused (it could write another
  module's setting), as are NaN and Infinity; each save reads the file again under a lock, so two workers' saves are both kept.
- **Mutes and letters (chat 0.3.2, forum 0.11.2, messages 0.9.4).** A member is muted, or a mute lifted, only by someone who
  covers their roles; the moderators hide or keep only a letter that somebody reported.
- **A menu's link runs nothing (content 0.3.1).** An address with a scheme other than http, https, mailto or tel leads nowhere.

## 0.5.2

- **An address answered by the engine (nest-core 0.5.2).** `host.by_engine("/account/data")`: what is sent there (never
  a page read) goes to the engine process, where there is one. For a module that asks the others (`gather`) about
  something only the engine's state knows; without an engine nothing changes.
- **An account's data and its end reach the engine (keys 0.7.4).** Under `nest serve` with an engine, the data
  downloaded lacked what the one-process modules keep, and they never heard of an account deleted. The page says that
  the file downloaded is not a key.
- **A key for an account with an email (keys 0.7.4).** The setting `key_with_email` (off, as before) lets it make one
  too; where the account has a role beyond an invitation's, its page says that the key opens that work as well.
- **A session in use keeps its cookie (auth 0.12.2).** The browser's cookie is given anew whenever its session slides (at
  most once an hour), through an engine process too; before, it ended `session_days` after signing in, however often one
  came.
- **The list of conversations has a class name of its own (messages 0.9.3):** `conversations`, not `talk`, a word an
  application showing the module's pages inside its own may already style (one hid the whole list by it).
- **An unread letter is opened to be read (messages 0.9.2).** The inbox's own tab shows how many conversations have
  something new, as the folders' tabs do, and an unread one is marked in the list: a letter counted elsewhere is found
  where it waits.
- **The panel is clearer, and usable on a phone (admin 0.8.0, nest-core).** An application may give its panel a calm
  accent (`accent`: `theme`, as until now, `blue`, `slate`, `violet`), so red there means trouble alone; error words are
  red, warnings amber, each checked for contrast in light and dark. The breadcrumb reaches the page shown. Tabs are one
  row that slides on a phone and a tablet; tables have columns by their content, and those marked `cards-on-phone` are a
  card a row; whatever is tapped is 44 px high; the menu opens from the keyboard. A refused form comes back to its page
  with the reason and what was typed, instead of a bare "400" (a browser's form only: scripts and API clients get the
  answer they did); other errors are said in the panel's frame; `toast()` is shown there without the notifications
  module too. What waits has its number in the menu and the phone's bar. Pieces for any admin page (`admin/ui.html`): a
  state with its word, a title with its actions, a table, a notice, a question before a risky act (a name typed for the
  worst), times as "3 min ago" with the hour on hover. A question asked of a script (no `text/html` in its `Accept`) is a 409 that
  says so. A refused form's long texts come back too. A home panel may stand `first`; under an accent of the panel's own a
  number that waits wears it, only a count of trouble is red. See the guide, "The panel's pieces".

- **Charts one can read on a phone (admin 0.8.0).** `nest_admin.charts.line` is as tall on a phone as on a desktop, its
  words at their own size; the values stand in a line above the graph (its legend too), never in a box over it; a finger
  drawn along it reads while the page still scrolls. Made in linear time (a day of checks a minute for two servers: from
  seconds to tens of milliseconds), many points thinned with every peak kept. New, all optional: `times`, `gap` and
  values of None (the line breaks), `spans`, `limit`, `zero=False` (with a note), `zoom`, `id` and `nestCharts.add` for
  points as they come. Marks are flags one can tap. The eighth colour is no longer red. `charts.spark`: a tiny line in one
  quiet colour, red with a word only past a limit. The charts' look is in `charts.css`; `.chart-tip` is gone.

- **The keeper's servers and sites, clearer and never held (keeper 0.13.0).** Its pages use the panel's pieces: every
  state with its word, tables read as cards on a phone, times in the application's time zone, the pages beside Sites
  (groups, applications, packages, tokens) one row of tabs. What a page asks of an agent and a server's helper is asked
  side by side and waited for a second and a half (`nest_keeper.quick`): one that hangs shows what it last said and
  holds no page. Stop, restart, upgrade, roll back, a deleted archive, a forgotten server or site, new scripts and a
  revoked token are asked first, on the server's side too: **a script that posted to those pages now sends
  `confirmed=yes`** (the REST API is unchanged). A refusal comes back to its page; what was done is said there. A
  server's job is followed in its own part of the page, without htmx (`follow.js`: `data-follow`, for any page of the
  keeper's). What the code says in English (a refusal, why a server does not answer) is shown in the reader's language
  (`nest_keeper.words`), what a server's nest-host refuses with too. Needs admin 0.8.
- **What waits, by who asks (admin 0.8.0).** `admin.waiting` is given the request, so a module may count only what this
  person sees. On a phone's cards a long label makes its row taller, never lies over its value.

- **Pictures sent by visitors and members can no longer fill the memory (media 0.1.3, contact 0.4.1, issues 0.4.1,
  forum 0.11.1).** `nest_media.clean_sent`: a still picture only (an animation is refused before a frame of it is
  decoded), of at most 25 megapixels, or a JPEG of up to 65 decoded at a fraction of its size (a phone's 48-50 megapixel
  photo is taken as before; one decoded whole all the same, progressive or with its colours in separate scans, keeps to
  25: `nest_media.row_by_row`), one at a time in a process, few waiting. The contact form's photos, a report's screenshot
  and the forum's pictures go through these limits; a message is checked, and its hour's limit, before its pictures are
  read, and each try with pictures counts (`photo_tries`, `screenshot_tries`). An editor's animation has a limit of all
  its frames together.
- **Votes (rating 0.2.1).** A visitor's cookie is taken only as this module makes it: one written by hand could change
  or take back a member's vote. Members behind one address never take over each other's vote. `members_only` (off):
  only signed-in members vote.
- **Names (auth 0.12.1, forum 0.11.1, keys 0.7.3).** `unique_names` (off): an account's name is its own alone, a name
  of 3 to 40 characters, neither an email nor an address, in the letters of one alphabet; `reserved_names` (empty): words
  only accounts with a role may have in theirs. The forum's own choice of a name keeps to the reserved words too. Names
  are compared as they read: whatever is invisible left out, ş and ţ with a cedilla as ș and ț, whatever their case; and
  a name the application knows someone else by (`people.find`: a game's character) is taken too. A new account of the
  keys module whose name is refused so has none of its own. `name_problem`, `tidy_name`, `name_for_new`, `with_permissions` exported.
- **A mark for those who moderate (forum 0.11.1).** `staff_mark` (off): "moderator" under the name, beside the posts of
  active accounts that may moderate the forum, on public boards only and only beside the account's own name, never a
  name the application gives (a game's character: the mark would tell who plays it). With it on and `public_names`
  account, such an account chooses a name of its own, other than its character's, before it posts there.
- **A profile's old picture goes (forum 0.11.1).** The file of a forum profile's picture is deleted when another takes its
  place, when it is taken off and when the account is deleted, unless another profile has the same; before, each stayed
  on the disk. `avatar_tries` (10; 0: no limit): how many a member may send in an hour, counted before one is read.
- **Comments (comments 0.2.1).** `members_per_hour` (0: none): how many a member may send, counted by account. It and the
  guests' `per_hour` are counted in the same step as the comment is kept: several sent at once no longer pass them. An
  application may keep a member from writing by answering `comments.may_write` (a mute given elsewhere).
- **Push (push 0.1.1).** An address with another port, or a key no message can be sealed with (one stopped every run),
  is refused; `new_per_hour` (30) new browsers from one network address. What is due is sent eight at once, four seconds
  each at most, a run at most about twenty; an address that never answers while its push service does is forgotten. The
  forum tells a member's ten latest browsers.
- **Blocks in the chat (chat 0.3.1).** A blocked speaker's words in a talk are no longer sent live to whoever blocked
  them, nor shown in their list of talks (`talks(..., user_id=)`: the talk marked `blocked`). `blocked_by(db, speaker,
  among)`: which accounts blocked a speaker, for an application that delivers the messages itself.

- **Ticked letters handled in place (messages 0.9.1).** Deleting or putting aside the ticked letters of a folder
  answers htmx with the folder's list again, so one stays where one was (a game's book included). The live refresh
  sits on a wrapper, not on the form.
- **Letters deleted from one's own lists (messages 0.9.0).** A member deletes a conversation or a dispatch's copy from
  their lists, the archive too, theirs only (the others keep theirs; a dispatch and its reports stay). A new word in a
  deleted conversation brings it back, as it does from the archive. Several at once: ticked in a folder, deleted or
  put aside (`POST <route>/bulk`, only one's own). Deleting asks a second press, without a script.
- **Groups (messages 0.8.0).** Members who write together: a group (its scope, its kind and key, an application's),
  its head, its members and the invitations or requests waiting; its talk one conversation whose participants follow
  the members (one joining is in it from then, one leaving is out). A head leaving hands it to its oldest member; the
  last one leaving ends it. The inbox and the conversation name a group's talk by the group, without each member's
  "take no more" button. The service's `make_group`, `invite` (or a request, `asked`), `join`, `leave`, `hand_head`;
  an application keeps who may be in which (a game: a place's neighbourhood, its band's size). Dispatches can also be
  written as the application allows the member now (`messages.audiences`, `messages.audience_send`), and an
  officer's dispatch can be reported to the moderators and hidden.
- **Dispatches: one letter to many, one way (messages 0.8.0).** An application sends an office's letter to all of a
  place, or the administration's word, with `send_dispatch` (written once, a copy for each recipient, each by its own
  courier time). It shows in its kind's folder (`official`, `admin`, or the application's own, named in its locale) under
  a seal drawn from its kind. The kind, seal, audience and sender are the server's, so a member's letter can never pass
  for one. Blocks don't hold it back. A recipient answers whoever it names (`reply_to`, from the record). The sender
  sees how many read it. `notify=False` tells no phone. `send_letter` sends a letter in a member's name as the page would (a game's scribe). `GET
  <route>/unread` gives the unread count, dispatches included. Also: the inbox in three queries however many
  conversations (was two per row), a recipient who blocked the writer left out instead of refusing the whole letter,
  delivery without a request (`deliver_to`), one query for blocks, and a small "A private letter" mark on conversations.
- **A site's backups at the keeper, by site, and deleted by hand (keeper 0.12.0, the keeper 0.10.0; nest-host's `drop`).**
  A site's settings say whether its backups are copied to the keeper each night (`copy_backups`: off for a site whose
  archives are too large, a machine making pictures) and how many copies it keeps (`copies_keep`; 0: the keeper's
  `backup_keep`); a sleeping server's site follows them too. A site's **Backups** page lists the archives on its server
  and the keeper's copies, each with its size, and deletes one: a copy at the keeper (marked so the night's copy does not
  bring it back), or an old archive on its server through its helper (`POST /v1/sites/SITE/drop`, allowed by default,
  never its newest one).

- **The forum's actions as buttons (forum 0.10.2).** Every action (quote, edit, report, thanks, hide, follow, the bar's
  entries, tabs, pages) carries `forum-act`: a small button built on the theme's tokens, for a theme to dress.
- **The forum's actions as buttons (forum 0.10.2).** Every action (quote, edit, report, thanks, hide, follow, the bar's
  entries, tabs, pages) carries `forum-act`: a small button built on the theme's tokens, for a theme to dress.
- **Names on public boards (forum 0.10.1).** An account with a name of its own shows it (keepers, moderators); one with
  none shows as the application knows its person (a game: the player's character), is not asked for a forum name and is
  found by it when mentioned; only an account with neither is "A player #12" and asked for a name.
- **Names on public boards (forum 0.10.1).** An account with a name of its own shows it (keepers, moderators); one with
  none shows as the application knows its person (a game: the player's character), is not asked for a forum name and is
  found by it when mentioned; only an account with neither is "A player #12" and asked for a name.
- **The forum's permissions apart (forum 0.10.0).** `forum.moderate` (pin, close, hide, archive, move, merge, statuses,
  reports, the edits' history), `forum.mute` (keeping a member from writing) and `forum.boards` (the boards, their
  settings and their own moderators; the admin panel's forum pages), each its own row in the matrix (moderators hold all
  three by default).
- **The forum's permissions apart (forum 0.10.0).** `forum.moderate` (pin, close, hide, archive, move, merge, statuses,
  reports, the edits' history), `forum.mute` (keeping a member from writing) and `forum.boards` (the boards, their
  settings and their own moderators; the admin panel's forum pages), each its own row in the matrix (moderators hold all
  three by default).
- **The forum as data; pictures by the settings (forum 0.9.0).** `/api/b/<slug>`, `/api/t/<id>`, and their reply,
  new topic and thanks (JSON, the pages' checks: access, mutes, the rate, names, staff topics; bodies as cleaned HTML):
  for an application drawing the forum its own way (a game's assemblies in its book). Pictures as the site can keep
  them: `pictures` (off by default) and `avatars`, `picture_types` (jpeg, png, webp; gif if named), `picture_mb` (2),
  `picture_px` (1280), `pictures_per_post` (2), `pictures_member_mb` (10) and `pictures_total_mb` (300): each stored
  picture's size kept and counted; none taken past a limit.
- **The forum as data; pictures by the settings (forum 0.9.0).** `/api/b/<slug>`, `/api/t/<id>`, and their reply,
  new topic and thanks (JSON, the pages' checks: access, mutes, the rate, names, staff topics; bodies as cleaned HTML):
  for an application drawing the forum its own way (a game's assemblies in its book). Pictures as the site can keep
  them: `pictures` (off by default) and `avatars`, `picture_types` (jpeg, png, webp; gif if named), `picture_mb` (2),
  `picture_px` (1280), `pictures_per_post` (2), `pictures_member_mb` (10) and `pictures_total_mb` (300): each stored
  picture's size kept and counted; none taken past a limit.
- **The forum's community side (forum 0.8.0).** A member's profile (`/u/<id>`, on boards of the accounts' own names):
  a picture, a line under their posts, what they wrote and the thanks they had. "Thanks" on a post (once, never one's
  own). Pictures with a post (up to 4, through nest.storage, served by media): each made anew as WebP by Pillow, no
  metadata kept, no SVG, 8 MB and 40 megapixels at most. A poll with a new topic (2 to 8 choices, one each, changed while
  open, closed by its author or a moderator). Nothing a member writes runs as markup: bodies cleaned by the editor's
  allow-list, every other word escaped (titles, names, lines, polls, statuses, reasons, searches), tested so.
- **The forum's community side (forum 0.8.0).** A member's profile (`/u/<id>`, on boards of the accounts' own names):
  a picture, a line under their posts, what they wrote and the thanks they had. "Thanks" on a post (once, never one's
  own). Pictures with a post (up to 4, through nest.storage, served by media): each made anew as WebP by Pillow, no
  metadata kept, no SVG, 8 MB and 40 megapixels at most. A poll with a new topic (2 to 8 choices, one each, changed while
  open, closed by its author or a moderator). Nothing a member writes runs as markup: bodies cleaned by the editor's
  allow-list, every other word escaped (titles, names, lines, polls, statuses, reasons, searches), tested so.
- **Forum notices (forum 0.7.0).** Members follow topics (those they write in, by choice) and boards (their new
  topics); a reply in a topic followed, a new topic in a board followed, one's post quoted (a link to it) and one's name
  mentioned (`@Name`: the accounts' names on public boards, the application's own on a scoped one) make a notice, once
  each (the strongest reason), never to the author nor to one who may not read the board. Notices on the site
  (`/notices`, the bar's count, read when their posts are seen), on the member's devices (through the push module, when
  they asked on `/settings`), and in a daily mail of what they were not told yet (the scheduler's `forum.daily`, 08:00,
  for those who asked). `/settings`: what one follows, how one is told.
- **Forum notices (forum 0.7.0).** Members follow topics (those they write in, by choice) and boards (their new
  topics); a reply in a topic followed, a new topic in a board followed, one's post quoted (a link to it) and one's name
  mentioned (`@Name`: the accounts' names on public boards, the application's own on a scoped one) make a notice, once
  each (the strongest reason), never to the author nor to one who may not read the board. Notices on the site
  (`/notices`, the bar's count, read when their posts are seen), on the member's devices (through the push module, when
  they asked on `/settings`), and in a daily mail of what they were not told yet (the scheduler's `forum.daily`, 08:00,
  for those who asked). `/settings`: what one follows, how one is told.
- **Forum moderation (forum 0.6.0).** Members report a post (once each, never their own, a reason if they will); the
  moderators' queue (`/reports`, the bar's count) hides it or keeps it. A moderator keeps a member from writing for a
  while (`mute_hours`: an hour, a day, a week; told until when). A board has its own moderators (the admin panel: by
  name or email), for it and the boards in it, beside the forum's. A board where only its moderators start topics
  (announcements: members reply). A board's statuses (`Received, In progress, Done, Declined`): a topic given one,
  shown and filtered by. Topics moved to another board of the same kind, merged into another. Each edit keeps the body
  before it, for the moderators (`/p/<id>/history`).
- **Forum moderation (forum 0.6.0).** Members report a post (once each, never their own, a reason if they will); the
  moderators' queue (`/reports`, the bar's count) hides it or keeps it. A moderator keeps a member from writing for a
  while (`mute_hours`: an hour, a day, a week; told until when). A board has its own moderators (the admin panel: by
  name or email), for it and the boards in it, beside the forum's. A board where only its moderators start topics
  (announcements: members reply). A board's statuses (`Received, In progress, Done, Declined`): a topic given one,
  shown and filtered by. Topics moved to another board of the same kind, merged into another. Each edit keeps the body
  before it, for the moderators (`/p/<id>/history`).
- **A fuller forum (forum 0.5.0).** What is new to a member is marked (a topic, its board, the bar's count), up to
  the first post not yet read; a board or the whole forum is marked read at once. Every post has its own address
  (`/p/<id>`, at its page) and its number; "Quote" puts a post's words (those selected, else all, never a quote of
  a quote) into the reply under its author's name. An activity page (`/recent`: every topic, new to me, no reply yet,
  where I wrote) and a search of the public boards (`/search`: through `nest.search` when the application has it, its
  index kept as posts come, change, hide or go, `nest forum reindex APP`; else in the posts themselves). On a phone the
  tables are cards. Public boards with the accounts' own names never show what the application calls a member: an
  account with no name chooses one before its first post (not taken, not an email). A board with a scope never leads
  out to the public forum, and says when a member may only read it. Members' read state goes with their account
  (`account.forget`).
- **auth 0.12.0:** `name_taken`, `rename` exported. **editor 0.2.0:** `plain` exported; a `nest:insert` event on the
  textarea puts HTML in at the end (a forum's quote).

- **nest-host forgets old releases.** `POST /v1/forget {repo, tags}` (a job, allowed wherever `pull` is) takes releases no longer wanted off a server's disk with `nest-site forget REPO TAG...`; one an instance runs on is kept (Docker refuses it), and a release let go is pulled again if ever wanted. The saga keeper asks it after each upgrade.

- **nest-host:** a server whose ALLOW names `setting` allows a world's `mail` too (both write a world's environment
  and restart it), so a server enrolled before the mail action takes it with its scripts' update.

## 0.5.1

- **Line charts with hover (admin 0.7.0).** `nest_admin.charts.line`: a few series on one axis as SVG (2px lines, a
  hairline grid, round ticks), the series' colours in a fixed order validated for colour blindness in light and dark,
  a legend for two series or more, each named at its end when four or fewer, the events as dashed lines, a table view
  of every value; `charts.js`: a crosshair snapping to the nearest point, one tooltip with every series' value there,
  the arrow keys on a focused chart; the words keep their size however wide it is drawn.
- **A module's own menu (admin 0.7.0).** `admin.menu`: groups a module gives the menu as they are now (a keeper's
  games, each its link); a page may keep its module's settings off its tabs (`admin: settings_tab: false`); a module
  moved to another group by the application takes its pages with it (nest-core 0.5.1).
- **keeper 0.11.0:** its menu: Servers and Sites.
- **nest-host: a world's mail** (`POST /v1/sites/<site>/mail`: its SMTP account, its sender, its contact address,
  written in its environment by `nest-site mail`, then restarted); a job's record never gives its arguments back
  (a world's keys, its mail account). Servers take it by their scripts' update.

## 0.5.0

- **What waits, on the panel's home (admin 0.6.0).** A tile a module with something waiting (reported messages, chat
  reports, new issues, contact messages: `admin.waiting`), linked to its page, shown to whoever may open that page.

- **Live dashboards (admin 0.6.0).** A dashboard panel may follow a topic (`live_topic`); its tiles marked `live` take
  the topic's `tiles` events (`{key: value}`) as they come (`live.js`, one event stream a topic, Nest's
  `/_nest/events`, paused while the tab is hidden); a tile may carry a short curve (`spark`). A panel may be shown to a
  permission's holders (`permission`) instead of a role.

- **The panel's own frame is a dashboard (admin 0.6.0).** On a desktop a rail at the left (the brand, a module's
  switcher (`admin.switcher`: a keeper's games, a game's worlds), the menu, the site's link, the language, who is
  signed in) and a bar above the work (where one is, from the menu; a bell with what waits, `admin.waiting`); below
  64rem the rail is a sheet the Menu button opens; on a phone a bar of the main sections at the bottom (the first
  groups, "More" for the rest). No script. Pieces for any admin page: `.tiles`/`.tile` (a figure, its label, a
  warning), `.cards`, `.state-dot`, `.danger-zone`, `.cards-on-phone` tables, `.badge-count`; a dashboard panel may
  give `tiles` and a `chart` (markup).

- **Permissions and a matrix (nest-core 0.5.0, auth 0.11.0, admin 0.6.0).** A module declares what may be done in
  its `module.yml` (`permissions: name: {label, level: read|write|danger, roles: [...]}`); a route asks for one
  (`Depends(require("players.orders"))`), a template too (`user.can(...)`). Which role holds what is the matrix's word
  over the modules' defaults (Accounts → Permissions: a table of every permission against every role, a tick changed
  from its default kept in `auth_role_permission`); a site adds its own defaults with auth's `grants` setting
  (`"moderator: issues.answer"`). Every worker reads the matrix again within 30 seconds of a change.
  - **Every admin page guarded at its mount:** the panel now mounts each module's pages behind its roles (its own and
    its pages') or any permission its module declares, so a page that forgot its own guard is no longer open to anyone
    (as the reported messages and the ratings were). An admin page may name its `permission:` (and each of its
    `pages:` theirs); the menu shows what a user's roles or permissions open.
  - **The audit log** (`auth_audit`, Accounts → Audit log): who changed what, to what, before and after, why, where
    (`nest_auth.record(...)`); a change of an account's roles or of the matrix is kept there.
  - `user.covers(roles)`: whether a user holds every role of an account (none acts on an account holding a role it
    does not hold itself).
  - A hand-off may give, by default, `keeper, admin, gamemaster, moderator, editor, viewer` (`handoff_roles`).
  - **Roles in a part only:** a role held in a scope (`auth_grant`: "game:voievodate", "world:alfa"), given and taken
    on an account's page among the scopes the application offers (`auth.scopes`); `user.can_in(scopes, perm)`,
    `require_in(perm, scopes_of)`, `require_somewhere(perm)` (a list showing its user's part only).
- **The community modules' permissions** (forum 0.4.0 `forum.moderate`, chat 0.3.0 `chat.moderate`, comments 0.2.0
  `comments.moderate`, messages 0.7.0 `messages.judge`, rating 0.2.0 `ratings.manage`, issues 0.4.0 `issues.answer`,
  contact 0.4.0 `contact.manage`, content 0.3.0 `content.edit`), their defaults the roles that held them before; the
  keeper 0.10.0: `servers.view` (its pages) and `servers.manage` (every change). Tests: `test_permissions.py`.

- **messages 0.6.2, rating 0.1.4: their admin pages guarded.** The admin panel guards nothing by itself (a module's
  pages guard themselves), and these two did not: anyone, signed in or not, could read the reported messages and hide
  or keep them (`/admin/messages/`), and close, reset or forget ratings (`/admin/rating/`). The reported messages are
  now the moderators', the ratings the administrators' (rating now depends on auth). Test: `test_admin_guards.py`.

- **keys 0.7.0: the key shown, not only downloaded.** *Make a new key* on the account page (a word first when a kept
  key would stop working) shows the key in a panel: its link to copy (the clipboard, else the field selected) or send
  oneself (`navigator.share`), a QR code of it (an inline SVG, `segno`, a new dependency) for the other device's camera,
  the code, and the file as a second way (its link put in the page while clicked, no reload after it). The key counts
  as kept only once its player says so or has copied, sent or downloaded it (`/cheie/salvata.json`), no longer by
  being made. A social app's own browser (Facebook, Instagram, Messenger, TikTok…: `service.in_app`) is told on the
  start and account pages that files do not download there and the account stays in that app. The key's field takes
  the code, its link, or the whole file pasted.

- **keys 0.6.0: a group's invitation kept and counted.** A group's code is kept (its link is public: shown again), the
  accounts each invitation made are kept (`accounts`, migration `keys_0007`), and an invitation may be deleted (its link
  no longer works; its accounts stay): `keys.invite_delete`.

- **keys 0.5.0: a group's invitation.** An invitation may be good for many (`uses`, migration `keys_0006`: one account
  for each who opens it, till its places or its days end; `nest keys invite … --uses N`, the admin's "how many
  people", nest-host's `uses`, `nest-site account SITE --invite ROLE DAYS USES [NAME]`). Its page asks the age first
  (`adult_age`, 16); a group's counts each account it makes against the network's new accounts of the day. Listed and
  extended for other modules (`keys.invites`, `keys.invite_make`, `keys.invite_extend`: more people, more days).

- **nest-core: a PostgreSQL backup put back as it was.** `nest restore` drops the tables of the database the dump does not
  hold before putting it back: an older backup restored under newer code no longer leaves the newer tables behind with
  the older migration marks ("relation … already exists" at the next start).

- **nest-core: the event stream's keep-alive is an event** (`event: ping` every `PING_SECONDS`, 15), no longer a
  comment: a page's script hears it, so it can tell a living stream from one dead without saying so (a phone whose
  network changed) and open it anew.

- **deploy: a site stopped on purpose is not said to be down.** `nest-site upgrade|retag|restart|stop|restore|rollback`
  writes `/var/lib/nest-site/watch/SITE.maint` (the time, in epoch seconds, its alerts are held till): while it runs,
  `NEST_MAINT_MAX_MINUTES` (60) ahead, in case it is cut short; once it ends, done or failed,
  `NEST_MAINT_GRACE_MINUTES` (5) ahead. `nest-watch` neither asks a site whose flag holds a time to come nor counts
  its failures (its count begins again after); `nest-watch status` says *in maintenance till*. A nested run for the
  same site (retag's upgrade, an upgrade's rollback) leaves the flag to the outer one.

- **deploy: a watchdog on the server, invitations, a safer restore.** `deploy/site/nest-watch` (with its systemd
  service and timer): every two minutes each site of the server is asked (a world's `/joc/status.json`, a site's
  `/healthz`) on its local port; one down twice running is told once by ntfy and/or mail (its `/etc/nest/watch.conf`),
  reminded every `WATCH_REPEAT_HOURS`, and told again when it answers (the keeper at home cannot see a server when
  home is down). `nest-site account SITE --invite ROLE [DAYS] [NAME]` and nest-host's `account` action with
  `{"invite": true, "role", "days", "name"}`: a one-time link (`nest keys invite`) instead of an account with a
  password. `nest-site restore` takes its safety copy of a site on PostgreSQL too (it took one only of SQLite files).

- **auth 0.10.0: in production, nobody becomes the administrator by registering first.** A site with no account
  let anyone register (registration off or not) and made them its administrator. Now only where
  `first_account_admin` lets it: `auto` (the default) in development, never in production (`NEST_ENV=production`;
  `yes` or `no` say it outright); otherwise `/register` follows `allow_registration` alone and the account is an
  ordinary one. In production the administrator is made with `nest auth create-user APP EMAIL --role admin
  --password-stdin` (`nest-site SITE account EMAIL`, as before).
- **auth 0.10.0: a hand-off takes over no account it did not make.** It found any account by its email and gave it
  the keeper's roles, password and all. Now an account a hand-off makes is marked (`via_handoff`, migration
  `auth_0005`; the accounts made by hand-offs before, an email and no password, are marked by it); one with the same
  email made otherwise (registered, made from the command line) is refused (403, logged), its roles untouched.
  `nest auth allow-handoff APP EMAIL [--off]` lets a keeper sign one in on purpose.
- **nest-site create: the proxy's hop is trusted, never `*`.** With `NEST_TRUSTED_PROXIES=*` the visitor's
  address was the leftmost `X-Forwarded-For`, which a visitor writes himself (Cloudflare appends to it): any
  address could be claimed past the limits counted per address. A new instance's `.env` gets
  `127.0.0.1,::1` and the subnet of the docker network it joins (docker-proxy reaches the container from its
  gateway; `172.16.0.0/12` when docker does not say): the address taken is the rightmost one not trusted, the one
  Caddy or Cloudflare added. Instances made before keep their `.env`: change the line in `/etc/nest/SITE.env`
  by hand and restart them.
- **nest-core: `nest.mail`.** `send(to, subject, text, reply_to=None, *, environ=None) -> bool` mails plain text
  through `NEST_SMTP_URL` (`smtp://user:password@host:587`, STARTTLS; `smtps://…:465`, TLS from the start) from
  `NEST_MAIL_FROM` (`NEST_SMTP_TIMEOUT`, 20 s); unset or refused, it says so in the log and answers False, never
  raising. `send_async` sends it in a thread, for async code.
- **contact 0.3.0: a new message mailed as well as kept.** With `forward_to` set (an address no page of the site
  shows) and mail said in the environment, each new message is mailed there once, after the visitor has their
  answer (subject `[Site] Contact: <topic>`, the message and its page, a link to it in the admin panel; Reply-To
  the writer's email, when they left one); the same message sent twice is kept and mailed once.
- **chat 0.2.0: a timed mute.** A moderator keeps a member from writing in the chat for one of `mute_hours`
  (hours; 1, 24, 168 by default): from the admin panel's *Chat* page (a reported message's writer; the mutes
  holding now, each to lift) or from a message's menu (`POST <route>/mute/<message>` with `{"hours": N}`,
  `POST <route>/unmute/<account>`, role moderator). The mute is kept in `service.say` itself, so an application's
  own routes refuse a muted member too: a `ChatError` with code `muted`, `until` (in the `timezone` setting,
  "12.12.2026 18:00") and `until_iso` (UTC). Table `chat_mute` (migration `chat_0002`). **Fixed:** the chat's admin
  pages and their actions now ask for the moderator role themselves; before, anyone could read the reports and
  hide a message. The room's form says the characters allowed as set (`max_length`), no longer always 500.
- **keys 0.4.0: one's own data, one's account deleted, one-time invitations.** The account page (`/cont` of the
  keys' route) downloads what the site keeps of the account as JSON (*Descarcă-mi datele*, `POST <route>/cont/date`):
  the account (never its password's hash), its devices, its passkeys' names and dates, its key's dates, and what
  each module answering **`account.export`** (a user id → a dict) adds, under that module's name. *Șterge-mi
  contul* (`<route>/cont/sterge`, the word ȘTERGE or DELETE typed) deletes it as the purge does (`account.forget`
  first; its key, passkeys and sessions go; every device is signed out), never an administrator's. Both are
  counted an hour per account (`account_actions_per_hour`); after it, `after_delete` or the module's first page,
  which says so. **`nest keys invite APP --role tester [--days N] [--name X] [--base URL]`** (or the admin panel's
  *Keys* page) makes a one-time invitation: `<base><route>/invitatie#<code>` (the code after `#`, read by the page
  as the key's link is; kept as its SHA-256, migration `keys_0005`), good once until it ends (`invite_days`), for a
  role among `invite_roles` (default `tester`); opened, it makes a keyless account with that role, signs the
  browser in and goes to `play`. `public_url` gives the CLI the site's address. **`new_accounts`** (on by
  default) off, or `new_accounts_per_day: 0`: the module makes no account (no *Start playing*, `/nou` answers 403,
  `keys.starter` raises `Closed`, a `TooMany`) and only signs in with a passkey or a key: a site of email and
  password (a keeper) adds it for passkeys alone. An account with an email gets no key (the admin panel's *A new
  key* and the account's own refuse it: it comes back by its email). **nest-core:**
  `gather_named(name, key)`, each answer with the module that gave it.

- **keys 0.3.2: an account with an email may keep a passkey too.** The account page (`/cont` of the keys' route)
  shows an account made with an email and a password (an administrator's) the same fingerprint, face or PIN
  button; no character's key (its way back is the email); a line saying the password is only for signing in with
  the email, with a link to it.

- **nest-core: the form token's cookie lasts a year** (`Max-Age`, as long as a sign-in may), no longer the browser's
  session: a phone that ends the browser in the background keeps the sign-in (its cookie lasts days) but dropped the
  token's, so a page it brought back had every form and change refused until reloaded.

- **keys 0.3.1: no key file from a refusal.** "Download a key" saves the file only when a key came back (a refusal had
  saved one with `undefined` for its link and code), and a page that drives the account's buttons itself marks it with
  `data-keys-own` (a game showing the account in its own window): keys.js then leaves them to it, so one tap no longer
  sends two passkey requests.

- **messages 0.6.0: a message may take a while to reach the others.** The application answers `messages.delay`
  (`{sender, recipients}` → seconds; a game's courier): the message's `arrives_at` (migration `messages_0003`); its
  writer sees it at once (and that it is on its way), the others from then on: their inbox, its unread and the
  conversation hold it back until then, and `messages.delivered` carries `arrives_at`. None answered: at once, as before.

- **messages 0.5.0: the application told when a message is delivered** (`messages.delivered`: the conversation, who
  wrote and their name as written, its subject, the recipients who take messages from them), for a game's notices on
  the phone. **forum 0.3.1:** a post written in the editor shown cleaned whatever the application (the filter no longer
  asks the module host what it cannot answer).

- **editor 0.1.0 (new): a small rich text editor for what members write.** Any form's `<textarea data-rich>`
  becomes a toolbar (bold, italic, underline, struck, a heading, lists, a quote, a link) over an editable area,
  its HTML back in the textarea (always in blocks); without scripts the textarea stays plain. It starts on pages an
  application embeds (`nest:embedded`) and on what htmx puts in. On the server, `nest_editor.clean(html)` keeps
  a short allow-list (nh3; links to http(s), mailto, the site; `rel="nofollow noopener"`), `rich_text` shows a body
  (the editor's HTML cleaned again, plain text in paragraphs), `plain_text` its words. `pages: false`.
- **messages 0.4.0, forum 0.3.0: written with the editor when the application has it** (cleaned on the server, shown
  with `rich_text`; bodies written before stay plain text); the inbox previews a letter's words.

- **messages 0.3.0: choosing whom to write to, Sent, names as they were, refusing and reporting.** An application
  answering `people.search` gives the "To" field its choices as one types (`GET <route>/people?q=`, the module's
  `picker.js`, which also starts on pages an application embeds: the `nest:embedded` event). Folders: received,
  **sent** (the conversations one wrote in, by one's last message), archived, **blocked**. Each conversation keeps
  its participants' names and each message its writer's **as they were when written** (migration `messages_0002`),
  so a name changed or gone later does not rewrite old letters. A member may **take no more messages** from another
  (no new conversation from them, their words hidden from the one who refused them) and **report** a message to the
  moderators: the admin panel's *Messages* page (role moderator) hides or keeps it, and counts what waits.

- **A SQLite backup restored onto PostgreSQL is copied in.** `nest restore` of an archive holding the application's
  SQLite database (`data/app.db`, no server dump) into an application bound to PostgreSQL now makes every module's
  schema there (its migrations), copies every table in the order of its foreign keys (booleans made booleans), sets
  the id sequences past the copied ids, and sets the SQLite file aside (`app.db.copied-to-postgres`):
  `nest.ops.sqlite_into_server`. A world moved from SQLite onto a server's PostgreSQL keeps all it had (tried on a
  world's 308,492 rows in 95 tables: 45 s).
- **admin 0.5.1: the panel on a phone.** The menu column is never pinned over the page as it scrolls (its sticky rule
  outranked the narrow screen's), and folds behind a *Menu* button (a checkbox, no script) so a page begins with itself.
- **keys 0.3.0: a new key from the admin panel.** *Keys* (the administrator's): the accounts kept by a key, found by
  name or number; *A new key* makes one (shown once, as its code and its link) and the old one stops working: a
  player who lost their key comes back.
- **The engine serves the admin panel's home** (with an engine module): its overview counts the worlds only the engine
  holds; a worker drew it with none (0 worlds, 0 players).
- **admin 0.5.0: a module's several pages in the menu.** A module's `admin:` may list `pages:` (`{path, title, group,
  role}`): each is a link of the panel's menu, in its group (the application's `admin_menu` orders the groups), the one
  whose address is the longest match marked as the page shown. A module of many pages no longer puts a row of buttons
  on its first page.
- **keeper 0.9.1:** a one-time link to an archive (a restore by ticket) is a file in the keeper's data folder
  (`data/tickets/`): every worker sees it. It was kept in one worker's memory, so a server's download that reached
  another worker got 404 and the restore failed.
- **nest-host:** a restore into a site with no `backups/` yet (a world just made) makes it, owned like the site's data
  folder; it answered 409.
- **pwa 0.2.0:** an app's `name` and `short_name` may carry `{subdomain}`, the first label of the address it is
  installed from ("Voievodate · {subdomain}" at alfa.voievodate.ro: Voievodate · Alfa; at the bare domain, nothing
  and its separator): each instance of an application on its own subdomain installs as its own app.
- **nest-host.service may write `/etc/nest` and `/etc/caddy/nest.d`** (`ReadWritePaths`): under `ProtectSystem=full`
  the helper could not make a site's conf and `.env` (create, setting, issues-token, retire, retag) nor a game's
  shared settings; `game-env` now answers 500 with the reason rather than dropping the connection.
- **nest-host for several keepers:** `TOKEN_SHA256` takes several hashes, comma separated (each keeper its own
  token, ended alone), and `KEEPER_URL` several addresses: a restore by ticket tries each in turn until the keeper
  that issued it answers.
- **A keeper of several games.** nest-host `POST /v1/games/GAME/env` (only when `ALLOW` names `game-env`) writes a
  game's worlds' shared settings to `ETC/worlds.d/GAME.env` (0600; their names, never their values, in the audit
  log); `POST /v1/sites` takes `"game"`; `nest-site create --game NAME` gives a world `worlds.d/NAME.env` (else
  `worlds.env`, as before) and keeps `GAME=` in its conf.
- **A server reached straight (a VPS, no tunnel).** `nest-site address SITE HOSTNAME` (or `--off`) gives a site its
  own address through Caddy on the server: `CADDY_SITES/SITE.caddy` (`/etc/caddy/nest.d`), its own Let's Encrypt
  certificate, the site's port behind it with events streamed as they come (`flush_interval -1`: SSE unbuffered);
  `retire` takes it away. nest-host's `address` action (only when `ALLOW` names it) does it for a keeper:
  `{"hostname": …}` or `{"off": true}`.
- **nest-site create:** a new instance trusts its proxy's `X-Forwarded-*` (`NEST_TRUSTED_PROXIES=*` in its `.env`):
  its port answers on the loopback only, so whatever reaches it is the server's own Caddy or cloudflared, and the
  visitor's address and https are the real ones.

## 0.4.14

- **nest-host: an archive carried away** (`GET /v1/sites/SITE/backups/NAME`, only when `ALLOW` names `download`): a
  keeper moving a world to another server takes its backup this way.
- **admin: the settings in tabs.** With many modules, their tabs come under a row of the panel's groups (the
  application's `admin_menu`, else each module's `admin: group:`); a module with many settings in groups shows one
  group at a time, a row of tabs under it, and saving that tab changes only what it shows.
- **auth 0.9.0: hand-offs and roles that include others.** A keeper holding a site's hand-off key (`handoff_key`,
  secret) sends a browser to `/<auth>/handoff?t=…` with a signed token that ends within a minute and is good once
  (its nonce kept a day, table `auth_handoff`): the account it names is made at the first (no password) and its roles
  among `handoff_roles` follow the token. `nest_auth.handoff.service_token(key, purpose)` derives a bearer for a
  keeper's private reads. `implies` ("keeper: gamemaster moderator editor") lets a role include others. The account
  page lists the site's roles as checkboxes (those its admin pages and settings ask for), with a field for others.
- **nest-core 0.4.14:** a setting may carry `group` (a heading among its module's settings), `topic` and `scope`
  (an application's own words for its panels). **admin 0.4.0** shows the groups as headings.

- **admin 0.3.1:** a number left empty in a module's settings goes back to its default (a rule with no value of its own stays the module's); before, the whole tab refused to save.
- **messages 0.2.0:** an application may bar a member from writing (`messages.may_write`: the reason shown, or nothing), on a new conversation and a reply.
- **issues 0.2.2:** the writer may choose the category (optional; one of the board's); the admins keep or change it when they publish.

- **issues 0.2.1: one board.** `<route>/cunoscute` shows what the admins published, problems and proposals together, by category, each marked; three tabs (the board, my reports, write). `/propuneri` still lists the proposals alone.

- **issues 0.2.0: the board.** What the admins publish of the reports: known problems (under a title of theirs; the writer's words, screenshot and context stay private) and proposals (with their text), each with its status (proposals: considered, planned, done in a version, not for this game) and the admins' answers to everyone (`<route>/cunoscute`, `/propuneri`, `/p/<id>`). Votes are the **rating** module's (up or down, one per member), replies the **comments** module's (moderated); a member's reports list what they voted on; a message like a published one is shown it first. The keeper publishes, answers everyone and reads the votes through `<route>/_keeper/v1`. **rating 0.1.3:** `rating.voted_by` (what a member voted on, for another module).

- **keeper 0.9.0: automatic upgrades.** `POST /api/v1/releases` (`{"app", "version"}`, a token with the new **release** scope, which may do nothing else) tells the keeper a version is out: each site of that application (its agent's app name, else its name on the server) learns of it ("A new release" on Sites and on its page), and those whose Change page says **Upgrades: automatic** are upgraded at once through their server's helper (a backup first, rolled back if unhealthy), noted in their log as asked by the release. `nest-images push` announces each push when `NEST_KEEPER_URL` and `NEST_KEEPER_TOKEN` are set. The API is mounted without CSRF (a bearer token on every request; no cookie is read).

- **keeper 0.8.0: the sites in groups.** Groups named by the keeper's owner, nested to any depth (Public › Transport), a site in one (its Change page); **Groups** makes, renames, moves (never inside itself), removes (its groups and sites go up a level) and imports an indented text of groups and their sites (matched by name, address or name on the server). **Sites** shows them group by group, each with its counts (its groups' sites too), the troubled ones first and in a strip at the top, a group folded at a click, and a search with "only those with a problem". Its inline styles moved to keeper.css (the CSP refuses them).

- **auth 0.6.1: `nest auth set-password APP EMAIL`**, a forgotten password set anew by whoever runs the site (no current one asked; the account's sessions end). On a server: `sudo nest-site nest SITE auth set-password /src/… you@example.org`.

- **keeper 0.7.0: `GET /api/v1/servers`** (a read token): each server's name, helper's address and Cloudflare tunnel, never a token or a secret, for another keeper that routes through the same tunnels (a game's keeper). A server's tunnel is shown on its Change page and kept when the page is saved (0.6.0 showed it empty).

- **keeper 0.6.0: each server's Cloudflare tunnel on its Change page** (a UUID, checked; the keeper's own server: the setting `host_tunnel`), shown on Servers. A game's worlds (saga-keeper) route their addresses through it. `nest-images` builds `game-keeper` (the keeper with the games' worlds, from nest-saga, into the private sites' repository).

- **keeper 0.5.0: the servers' scripts updated from the keeper.** nest-host says each script's SHA-256 (`GET /v1/`); **Servers** shows whether a server's `nest-site` and `nest-host` are the keeper's own (the keeper's image carries them) and, when the helper's `ALLOW` names `self-update`, replaces them in one click (`POST /v1/host/update`: each checked by its hash, its first line and its syntax, written beside the old one and moved over; refused while a job runs; nest-host restarts on the new code). The scripts now live in `/opt/nest/bin`, linked from `/usr/local/bin` (`nest-host.service` runs it from there). `nest-site` without a command prints its whole header.

- **`nest-site issues-token SITE HASH`, nest-host's `issues-token` action:** the hash of a keeper's token for a site's issues set in its `.env` (only `sha256:` and 64 hex digits; the key named after the site's application), the site restarted. On by default; a server whose `ALLOW` is set names it there.

- **`nest-site issues-token SITE HASH`, nest-host's `issues-token` action:** the hash of a keeper's token for a site's issues set in its `.env` (only `sha256:` and 64 hex digits; the key named after the site's application), the site restarted. On by default; a server whose `ALLOW` is set names it there.

- **issues 0.1.0, a new module: members report what is wrong from where they are.** A signed-in member writes what happened (a bug, an idea, something else), with one screenshot if wanted; the page attaches its context (`?ctx=`: the version, the screen, the last errors) and the member sees their reports, the answers and when one is fixed. The server's errors (from its log) and the pages' (posted by their scripts) are caught and grouped by where they happen; one marked fixed and seen again opens again. The admins answer in the panel; the keeper reads and answers many sites through `<route>/_keeper/v1`, to a token whose hash the site keeps (`nest issues token`). Contact's defences against robots.

- **issues 0.1.0, a new module: members report what is wrong from where they are.** A signed-in member writes what happened (a bug, an idea, something else), with one screenshot if wanted; the page attaches its context (`?ctx=`: the version, the screen, the last errors) and the member sees their reports, the answers and when one is fixed. The server's errors (from its log) and the pages' (posted by their scripts) are caught and grouped by where they happen; one marked fixed and seen again opens again. The admins answer in the panel; the keeper reads and answers many sites through `<route>/_keeper/v1`, to a token whose hash the site keeps (`nest issues token`). Contact's defences against robots.

- **`nest-site upgrade` takes its backup with the image the site runs** (a world's retag onto a release with new migrations failed: the backup ran with the new image, which refuses a database its migrations have not reached; `current` had already been moved). `nest-images` builds `nest-storage` (server 2's storage, its own repository).

- **nest.ai 0.1.1:** `wait` exported, the job awaited, as the helpers do, for tools that send a job and wait for it themselves.

- **nest-site@.service joins the conf's `NETWORK`.** Before, only nest-site's own way of running a container did, so a site under systemd stayed on Docker's default network: nest-lab could not reach its engines, nor a Postgres site its server. The default is unchanged (`bridge`).

- **keeper 0.4.0: servers that sleep.** A server may be woken by another (*Woken by*, *Its name there*): an AI box beside server 2, whose nest-host sends the magic packet.
  - Its sites, when they do not answer, are **asleep**, not down.
  - An Upgrade, Restart or Restore wakes the server first and waits for it (up to 4 minutes).
  - Servers has a **Wake** button.
  - Its backups are copied while it is awake, when the nightly copy found it asleep (once an hour at most).

- **nest.ai 0.1.0 (new interface):** jobs for a model, sent and their results fetched later.
  - Kinds: `chat`, `describe` (a picture), `embed`, `image`, `train`.
  - Helpers `chat`, `describe_image`, `embed`, `image` send a job and wait for it, for tools and command lines only.
  - A module uses it with `bound_if`, so a site without it works as before.
  - Its first provider is the home AI box's (nest-lab's `ai-lab`).
- **nest-host: `wake`.** `WAKE=NAME=MAC,…` in `host.conf` (and `WAKE_BROADCAST`) names machines on the server's network it may wake.
  - `POST /v1/wake/NAME` sends the Wake-on-LAN magic packet; `GET /v1/wake` lists the machines.
  - Use: an AI box that sleeps when idle, woken by a server beside it.

- **Backups leave out `logs/`** (a site's own log files, like `__pycache__` and the sized images).
- **contact 0.2.1**: the topic "A photograph of a place" in the locales.
- **contact 0.2.0: photos with a message.** A visitor may send a few photos (`photos`, 3 by
  default; `photo_max_mb`, 8) when the site binds nest.storage and has the media module. Each is
  read whole and written again without its metadata (no place, no camera), refused unless a JPEG,
  PNG or WebP photo (not an animation, not an icon), made at most 2560 pixels on its longer side,
  and kept under `private/` for the admins alone (their own route: no cache, no sniffing, a
  sandbox). If its sender agreed, an admin publishes it into a gallery (the page's own, made the
  first time in the album `album`, or one chosen) with their name as its credit; otherwise it is
  only seen. Rejected, or its message deleted, its file goes. At most `photos_waiting_max` wait
  at once; the keeper is told how many wait.
- **gallery 0.4.0**: a gallery may belong to a page of the site (`page`), a photo has a `credit`
  (shown in the lightbox, "Photo: …"); `gallery.publish` puts another module's picture into a
  gallery (cleaned as an upload is), `gallery.of_page` gives a page's photos, `gallery.choices`
  every gallery.
- **media 0.1.2**: keys under `private/` (and their sized copies) are never served.

- **One machine, many applications**: `NEST_COOKIE_SUFFIX` gives an application cookies of its
  own (`nest_session_keeper`, `nest_csrf_keeper`): a browser shares a host's cookies across its
  ports, so the applications of a developer's machine signed each other out. Unset (a server,
  each application its own host), nothing changes. nest-site sets it for an instance made with
  `--local`.
- **nest-site**: a world's memory is 2 GB unless its conf says otherwise (it holds its whole
  simulation; `create` writes it); `nest`, `account`, `backup` and the rest run in a one-off
  container beside the site, with their own memory (inside a busy world, a command that makes the
  application again passed its limit and was killed).
- **nest-site**: `create` always takes the release it names (an image left from an instance
  of the same name before is replaced); `list` leaves out `host.conf` and `db.conf`; `clone`
  makes the target's backups folder only when it is missing, and copies the archive through a
  container of the target's user when not run as root (a developer's machine).

- **A Postgres database in backups.** `nest backup` carries a bound Postgres
  database as a pg_dump (custom format) when the Postgres client is at hand, and `nest restore`
  puts it back with pg_restore (cleaned first, in one transaction) into the database the
  application is bound to then; `backup.json` says which (`server_databases`). An image of an
  application that may bind db-postgres has the client (deploy/Dockerfile `PG_CLIENT`, given by
  nest-images). nest-site `create --db postgres` makes an instance's own role and database on the
  Postgres server `db.conf` names (`DB_ADMIN_URL`, `DB_SITE_HOST`, `NETWORK`: the docker network
  its containers join), its binding (`NEST_BIND__NEST_DB=db-postgres`) and URL in its `.env`;
  nest-host's `POST /v1/sites` takes `"db": "postgres"` (where the server has a db.conf).

- **nest-host makes and ends instances**: `POST /v1/sites` makes one on a release and starts it
  (`create`; `CREATE_RUN`, `CREATE_LOCAL`, `DATA_ROOT` in host.conf), `account` makes an account
  in it (its password said once in the job's output), `retire` stops one for good (its conf put
  away, its data kept), `GET /v1/releases?repo=` lists the image tags on the server; each only
  where `ALLOW` names it (but the releases). nest-site: `create --start`, `retire`, `releases`.

- contact 0.1.0 (new): a contact form. A visitor writes (a name, an email if an answer is
  wanted, what it is about, the message, the page that sent them); the messages are kept for
  the site's admins (the admin panel: new, read, archived, spam) and deleted after a year; the
  keeper is told how many are new. Plain text only; robots meet a honeypot, a minimum time,
  a limit per address (kept only as a keyed hash) and a limit on links; no captcha service.
- **Instances on a release** (deploy/site/nest-site, nest-host): an instance of an application
  pulled at a release (a game's world) is a site too. `nest-site create` writes its conf
  (image, tag, port, data, `KIND=world`), `retag` moves it onto another release (backed up,
  migrated, healthy or rolled back), `clone FROM TO [--simulation]` makes one from another's
  latest backup (a game's copy whose worlds become worlds for simulations), `account` makes an
  account with a password said once, `list` shows them all. `RUN=docker` runs one as a plain
  container (no systemd unit: a developer's machine), `LOCAL=1` takes an image built here.
  nest-host does `retag` (allowed by default) and `clone` (only where `ALLOW` names it), and
  says each site's kind, release and runner.

- **Releases as images** (deploy/Dockerfile, deploy/site/nest-images): every image carries
  `/src/release.json` (the application, its version, each installed package's version, the
  repositories' commits, when it was built; `NEST_RELEASE` points at it); a build is tagged with
  its commits and `edge`, a push adds the version and `latest`, and a version already released
  from other commits is never pushed again. An application may live in a folder of its
  repository (`APP_HOME`, `APP_DIR`: a game's site beside its world). nest-images builds the
  game's worlds (`voievodate`) and its site (`voievodate-site`).

- maps 0.2.4: no map made and no place to list (no module's `map.points`), no page of maps in
  the sitemap: its page says there is none, not a page worth finding.
- admin 0.3.0: the panel's home is a dashboard. Each module may give it a panel (it answers
  `admin.dashboard` with the request: a title, a role, facts with their values and links, a
  table, links), shown to whoever has its role; the application's own panel (its version and
  Nest's, its modules, the size of its data, how long it has been up) is the administrators';
  under them, the pages by the menu's groups.
- auth 0.6.0: the accounts at a glance on the admin panel's dashboard (how many, new this
  week, signed in today, with a role).
- rating 0.1.2: its README states its version.

- admin 0.2.4: a module may put a bar above the admin pages (it answers `admin.bar` with the
  request: its markup, or None), what a page is about when that is not the page's alone (a
  game's masters: the world they look at).

- gallery 0.3.4: some photos of the published albums for a home page, others each day, one
  from each album first, each with its album's title (in the page's language) and address:
  `gallery_photos(8)` in a template, `lookup("gallery.photos", {"n": 8})` for a module.

- content 0.2.7: a `select` field may take its choices from another module
  (`choices_from: <lookup>`, answering `[{"value", "label"}]`): editors pick a settlement by
  its name while its code is kept; an empty value is the "none" choice, named; a value the
  lookup does not give is refused when saved. A select declared with `filter: true` filters
  the type's list in the admin (and is a column there), and "New" from a filtered list starts
  with its value; types without it are listed as before.

- seo 0.2.3: the **Hidden from search engines** setting (`hidden`): while on, robots.txt
  closes the whole site and every answer says noindex, nofollow (a meta tag in the pages
  and an `X-Robots-Tag` header on everything), for a site not yet ready to be found. The
  admin panel turns it off.

- content 0.2.6: the `content.entries` lookup gives each entry's id, excerpt, featured
  picture and publication date too, and its body when asked (`"body": True`): a module may
  show a type's entries as its own (a settlement's introduction and articles, on a region's
  site).

- **The keeper's copies kept apart, a cut-off restore unlocks** (keeper 0.3.1, the keeper
  application 0.3.1): a site's backup folder is never one already on disk (a site removed
  leaves its copies; a new one of the same name gets its own folder); copies are ordered and
  pruned by the time in their names, whatever the application's name. `nest-host`: a download
  from the keeper cut off, refused or not kept (a full disk) fails the restore cleanly, leaves
  no `.partial`, and never leaves the site locked.

- **The keeper keeps the sites' backups, and puts them back** (keeper 0.3.0, agent 0.2.0,
  the keeper application 0.3.0): with `backup_dir`, the keeper copies every site's backups
  each night (`keeper.fetch`) through its agent (`GET /_agent/v1/backups`, and each archive
  to the control token), checks each against its SHA-256 and keeps the newest
  `backup_keep` per site; a site behind another server's Cloudflare tunnel is copied the
  same way. **Servers** in the keeper: each server's `nest-host`, its token and its
  Cloudflare Access service token (kept encrypted), a site acted on by its server's helper
  (`host_url` stays the helper of sites with none; migration `keeper_0005`). **Restore…**
  on a site's page: an archive of its server, or the keeper's copy, which the helper
  downloads through a one-time link (`KEEPER_URL` in `host.conf`) and checks before
  anything is replaced; `restore` only when `ALLOW` names it. `nest-site restore` backs the
  site up first. The agent keeps 14 backups when asked for one (as `nest-site`'s `KEEP`;
  it was 7, and pruned the nightly ones).

## 0.4.13

- **An engine's mirrors.** With `NEST_ENGINE_MIRRORS=N`, a worker sends a visitor's reading requests (GET, their event stream) to their mirror (a process beside the engine that holds a copy of its state: `run/engine-mirror-<i>.sock`; the same mirror for the same visitor) and their writes to the engine; a mirror that does not answer is left alone a few seconds and the engine answers. The game master's pages always go to the engine. The engine says the step it stood at (`x-nest-seq`, the module's `engine.seq`) and a mirror asked next waits until it stands there too (`x-nest-after`, `engine.reached`), so a write just made shows. What a mirror is and how it follows the engine is the module's own (Saga: its mirrors).
- **One hash seed** for the engine and what it starts (`PYTHONHASHSEED`), and the engine told its own socket (`NEST_ENGINE_SOCKET`).

## 0.4.12

- **uvicorn in C.** nest-core installs httptools and uvloop (not on Windows): uvicorn's HTTP and event loop in C instead of h11 and asyncio's own. Under a load test, writing to a thousand live streams through h11 alone took a tenth of the engine's time.
- **Site images give memory back.** glibc maps large blocks on their own and returns them when freed (128 KiB), with two arenas: a process that wrote a big answer does not keep the space.

## 0.4.11

- **A worker vouches for the visitor to the engine.** The worker relaying a request finds who the visitor is (auth's `auth.vouch`, on its own core) and says it with its signed token (`x-nest-user`, never taken from a browser); the engine reads no session at all. A session remembered is answered without a thread. The engine writes no access log (the worker does).
- **auth 0.8.0:** `known(token)`, `to_vouch` / `from_vouch`, the vouch answered for engines.

## 0.4.10

- **Realtime: a topic's owner told who follows, while they follow.** `register(..., connect=, disconnect=)`: `connect(request, name, send)` is called when a page follows the topic (after its snapshot), with `send(event, data)` reaching that page alone (False once it is gone or too slow); what it returns comes back to `disconnect` when the page goes. A game keeps its connected players this way and pushes each its own view.

## 0.4.9

- **An engine process does not compress its answers;** the worker relaying them does (outermost, and what is already compressed is left as it is), on the cores the engine does not use.
- **auth 0.7.0: who a session is, remembered 30 s in each process.** Every request asked the database, waiting its turn at SQLite's gate: ~60% of a game engine's time under 250 players. Signing out, an account changed, switched off or removed forgets it at once in that process; in another within 30 s.

## 0.4.8

- **No cap on a worker's connections to the engine.** Each visitor's event stream holds one connection from a web worker to the engine process for as long as the page is open; httpx's default pool (100 a client) ran out at about 250 visitors with three workers, and every other request then waited for a free connection until it timed out. The proxy now opens as many as asked (keeping 200 alive).

## 0.4.7

- **Nest is MIT-licensed, said once at its root**: a `LICENSE` file, the README and the
  workspace's `pyproject.toml` (every package and module already said MIT).

## 0.4.6

- **nest-core: the machine's own health checks** (Docker's, every 30 seconds, from
  127.0.0.1) are left out of the access log, in production (gunicorn) and with `nest run`;
  visitors' lines, and health checks from outside, stay.
- **push 0.1.0: notifications on a visitor's device (Web Push), for any module.** Any
  module schedules what to say and when (`push.schedule`); every 30 seconds what is due is
  sent, after the module looks again (its `recheck` lookup: move it, change it, drop it).
  VAPID and RFC 8291 encryption with the `cryptography` package only (checked against the
  RFC's own example). Kept: the browser's push address, sealed under the site's key, and
  what waits for it; deleted once sent, or when the push service says the address is gone.
  Only the browsers' own push services are posted to.

## 0.4.5

- **nest-core 0.4.5:** a signed-in visitor's pages are sent `Cache-Control: private,
  no-cache` (no cache keeps them, nor the service worker); the web app's addresses
  (/sw.js, /manifest.webmanifest, /offline, /.well-known/) are one each, whatever the
  visitor's language.

## 0.4.4

- **base 0.2.4: checkboxes and radio buttons one size everywhere.** The form fields'
  style (full width, padding, a minimum height) is for text fields, lists and text areas
  only. Checkboxes and radios are 1.1rem in the site's accent colour, beside their words,
  on the sites and in the admin panel. Before, those outside a few wrapper classes came
  out bigger.

- **consent 0.1.1:** the lookup `consent.allowed`, so other modules can check a purpose
  without importing consent.

## 0.4.3

- **Module versions apply everywhere at once (nest-core 0.4.3, admin 0.2.2).** Choosing a
  version in the panel could leave the site running both: one worker on the new version,
  the others on the old. Refreshes then flipped between them.
  - A worker now signals its parent, the nest serve master, to reload every worker. A pid
    file may be stale or name a process in another namespace.
  - A worker never reloads alone: without its master, the change applies at the next
    restart.
  - A worker forked from the master (renewed after max_requests, or made when the master
    missed a reload) takes the versions chosen since, and drops the old code.
  - The change runs in the background. The page answers at once, shows it under way
    (download, checks, backup, migrations, reload), then reloads and says what was done or
    why not. Before, a change longer than the proxy's timeout (nginx, Cloudflare) showed
    nothing. One change at a time.
- **htmx 0.1.2: no request fails silently.** An answer that says why a form was refused
  (400, 409, 422) is shown. A server error, a proxy timeout or no network is told
  (a toast, or a notice).
- **auth 0.4.2: brute-force protection.**
  - An account is paused after 3 wrong passwords, from any address (`account_attempts`).
    Unknown emails are counted the same, so a pause tells nothing of who has an account.
  - An address is paused after 20 failures, on any accounts (`address_attempts`).
  - Pauses last `lockout_minutes` (15) and answer with `Retry-After`.
  - A wrong password waits about half a second before answering.
  - Guessing the current password on the account page counts against the account.
  - An address may create at most `registrations_per_hour` (5) accounts an hour.
  - Passwords easy to guess are refused: the most common ones, also with digits or signs
    after them; runs of one or two characters; keyboard and alphabet rows; ones built
    from the email.

- **seo 0.2.2:** the batch and the editor's suggestion take a module's own words (below).

## 0.4.2

- **core 0.4.2**: on a site with an address per language (`language_urls: prefix`), a first
  visit's form was refused ("CSRF cookie missing"). The middleware that reads the language
  from the address replaced the request's state, so the page's use of the form token was
  lost and the form's cookie was never set. The state is now updated in place.
- **consent 0.1.0** (new): cookies and consent for a whole site.
  - Every module declares its cookies, as configured now (`consent.cookies`); Nest's own
    are declared for it.
  - One notice, in plain words, asks only for the purposes that need consent: OK, Only the
    essential, or Choose (a switch per purpose).
  - The cookies page lists every cookie by purpose, who sets it and for how long, with a
    switch per service when a purpose has more than one.
  - Every module asks the same choice: in templates, in Python, in page scripts. A new
    cookie that needs consent asks again.
- **seo 0.2.1**: Google Analytics declares its cookies and, with the consent module, loads
  only once the visitor allowed statistics (its own question otherwise, now in plain
  words).
- **nest-images** builds and pushes transport-comun too
  (`miraur/nest-sites:transport-comun-…`).
- **maps 0.2.2**: a map tells the page it is ready (`nest-map:ready`, with the map and
  Leaflet), so another module can draw on it.

## 0.4.1

- **core 0.4.1**: `script-src` may be extended with the script sources core reviewed
  (`CSP_SCRIPT_SOURCES`, now only `https://www.googletagmanager.com`); any other script
  source is still refused, and styles stay `'self'`.

## 0.4.0

Nest core 0.4.0; the packages that need it say `nest: ">=0.4,<1"` (admin, content,
translations, keeper, registry).

- **Packages named by their identifiers, never by their words** (Nest core, every
  package): a package's title, description and admin page's words are in its own catalog
  under `@` keys (`"@title"`, `"@admin.title"`…, kept as `forum@title`), shown with
  `about(name, field, default)`; admin menu groups are identifiers (`admin: group:
  economy`, `admin_menu: [{group: economy, …}]`, labels `group@economy`). Every package
  has its Romanian words.
- **Module versions on a running site** (Nest core 0.4.0, admin 0.2.0): Admin → Modules in four
  tabs (Installed, Updates, Registry, History). Update a module, **Update all**, take one
  to any version in the registry (up or down) or back to the image's, add a module or a
  theme from the registry with the Nest packages it needs. The versions chosen are kept
  in the workspace (`packages/`, `nest.overlay`), so they survive a container's restart;
  a newer image wins over an older choice. Each change is checked (registry, sha256,
  signature when pinned, what it needs), backed up, migrated (down first for an older
  version, up after), proven to start in a new process, undone if it does not, and
  logged. A module's page moves its migrations up or down to any revision.
  `nest modules APP versions | version | migrations | migrate` do the same from a shell.
- **content 0.2.0** and **translations 0.2.0**: a translation's body is written in the same
  rich text editor as the original (`rich_editor()`, which content gives any admin form),
  not as HTML. Rich text is never kept as it was sent: a module that offers an html field
  for translation names its cleaner (`translatable: clean:`, required), and the form and
  imported files pass through it; content cleans a body again when it shows it, and before
  taking its text for the page's description.

## Since 0.3.0

Packages released after Nest 0.3.0, each with its own version:

- **Nest core 0.4.0** and **admin 0.2.0**: the admin menu is grouped (a module's
  `admin: group:` identifiers, an application's `admin_menu:`), each group opening to its pages; a
  module's pages get a **Settings** tab; `admin: settings_role:` lets a role other than
  administrators change that module's settings; settings may have `min` and `max`.
  Nest's own modules are grouped in Content, Community and Site.

## 0.3.0

**Documentation and running sites**

- **nest-framework.org**: the documentation site (`applications/docsite`), served by the
  new **docs** module: Markdown pages in a tree, a menu, search, pictures, and a reference
  page for every package, made from its manifest.
- **Deployment on a server with ISPConfig**: `deploy/site/` (the `nest-site` tool, the
  systemd units `nest-site@` and `nest-site-backup@`): one container per site, its data on
  the host, upgrades that back up, migrate and roll back by themselves.
- Every page's footer says it is built with Nest (`nest_credit`, asked by the theme contract).
- `nest --version`; versions stated in every package's and application's README.

**Modules**

- **docs**: as above.
- **agent** (new): a site's status, events, `nest check` and actions (a backup; a module's
  own, as the timetable's sync), for the keeper, to a token whose SHA-256 is all the site
  keeps (`nest agent token APP [--control]`).
- **keeper** 0.2.0: a dashboard of the deployed sites it watches through their agents:
  up or down and since when, uptime over 24 hours and 7 days, answer time, versions,
  pending migrations, backups, recent events, the production check, and the actions each
  site allows, with who ran which. The agents' tokens are kept encrypted.
- **keeper**: web checks for services that are not Nest sites (any address: up if it
  answers below 400); the agent's status format documented for other programs to answer;
  its own deployment kit (`applications/keeper/deploy/`): run your own keeper.
- **core**: `ModuleHost.host_of(package)` and `ModuleHost.app_name`.
- **nest-host** (`deploy/site/`): the keeper's hands on the server: restart, back up,
  upgrade and roll back the sites `nest-site` runs, from a site's page in the keeper,
  to a token; only those actions, only known sites, every job logged with who asked.
- **db**: `pending_migrations(nest)`, the modules of a running application behind their tables.
- **maps**: a map any module puts on its page (`maps.element`), lines and dots, maps that
  refresh themselves.
- **seo**: proposals for the pages of every module (`seo.text`), batches of thousands of pages.
- **admin**: what waits for someone shown on the panel's tiles (`admin.waiting`).
- **comments**: GentleSource (Glossword) imports.
- **redirects**: another module may ask it about an old address (`redirects.request`).

**Themes**

**Core**

- `nest.security.allow(response, "embed" | "geolocation")`: one page framed by other sites,
  or allowed to ask where the reader is; every other keeps the strict policy.
- `ModuleHost.translator()`, `ModuleHost.app_root`.

## 0.2

Plug-and-play modules (core and optional, enabled per application), the registry and
`nest packages`, `nest serve` (gunicorn master, uvicorn workers) with shared state and live
updates across workers, themes chosen in the
admin panel (paper, slate), languages with an address each, the content, gallery, maps,
seo, redirects, notifications and translations modules, one image for any application.

## 0.1

The host: manifests, the catalog and the plan, interfaces and providers, modules that own
no port, the admin panel, accounts, the first sites.
