# Smileys

Typed faces turned into emoji as one writes, a button with the usual ones, and buttons for bold, slanted and struck words.

**Version 0.2.0** · module · works with Nest `>=0.5.8,<1` · licence MIT

| | |
|---|---|
| package | `nest-smileys` |
| name in a manifest | `smileys` |
| category | community |
| reference | https://nest-framework.org/docs/reference/modules/smileys |

## Using it

In an application's `module.yml`:

```yaml
modules:
  - name: smileys
```

An emoji is a character, drawn by the reader's own device: no pictures, nothing fetched, nothing kept, no database, no page of its own.

## While one writes

A module's template gives the box `data-smileys` and asks for the script once, when the application has this module:

```jinja
{% if smileys_on is defined %}{% include "smileys/script.html" %}{% endif %}
<textarea name="body"{% if smileys_on is defined %} data-smileys{% endif %}></textarea>
```

- A face changes at the space or the new line after it, or as the form is sent. Backspace right after gives back what was typed.
  Nothing changes while a keyboard composes a word, nor in what is pasted.
- A button is put just after the textarea, with forty emoji. The box keeps the focus, so a phone's keyboard stays as it is. Give the form room for 44 px there
  (in a flex row it needs nothing). It is put in once the page's other scripts have run; one that looks for a form's button later says `button:not([type=button])`.
- The browser's undo gives the typed face back too, with the caret after it. A box tied to its form by `form="…"` is turned with it, wherever it stands.
- A box that comes later: `nestSmileys.attach(root)`, or the event `nest:embedded`; what htmx puts in is seen by itself.
- A box with the editor on it (`data-rich`) is left alone.
- For a script that draws lines itself: `nestSmileys.smileys(text)` and `nestSmileys.onlyEmoji(text)`, text in and text out (put it in with `textContent`).

## Bold, slanted, struck, a list

A box with `data-marks` has a small row of buttons over it: **B**, *I*, ~~S~~ and a list; Ctrl+B and Ctrl+I do the first two. They put `*`, `_` or `~`
around the words chosen (none chosen: around the one the caret is in), line by line, and pressed again take them away; the list puts a "•" before each line.
The text stays plain text. The server shows what is marked (`nest.text.marked`), as elements of its own around escaped words; a script that draws lines itself has
`nestSmileys.drawn(text)`. A mark opens before a word and closes after one, within a line: `2 * 3 * 4`, `a_file_name` and the addresses stay as they are typed.
The modules hub, messages and forum have a setting for it, `marks`, off by default. Classes: `marks-bar`, `marks-button`.

Colours: the theme's `--surface`, `--border`, `--text`, `--focus`, or `--smileys-bg`, `--smileys-line`, `--smileys-text`, `--smileys-focus`, `--smileys-over`.
They are the only way to colour the button and those of its panel: a site's rules for its buttons, such as `main button { background: … }`, do not reach them.
Where the button stands (`margin`, `align-self`, `flex`) is the page's to say.
Classes: `smileys-button`, `smileys-panel`, `smileys-row`, `smileys-only` (larger, for a message of emoji alone; the page puts it).

## When it is shown

The server turns the faces, with this module or without it, so that it is the same without scripts and in words already written. What is kept stays as it was sent.

```python
from nest.text import clip, marked, only_emoji, render_plain, smileys, smileys_html, unmarked

smileys("yes :)")                      # "yes 🙂": plain text in, plain text out; escape it afterwards
render_plain(text, faces=True)         # paragraphs, links, and faces outside the links
render_plain(text, marks=True)         # and *bold*, _slanted_, ~struck~
marked(text)                           # [(start, end, "b")]: the pieces, without the marks; unmarked(text): the words alone
smileys_html(cleaned)                  # an editor's cleaned HTML: in its text alone, not in links or code
only_emoji(smileys(text))              # one to three emoji and nothing else
clip(text, 90)                         # the first characters, no joined emoji cut in two
```

Give `smileys` the whole text, before it is cut in lines or links: a bracket that closes one opened earlier on its line is no smile, and no word with an address in it is touched.
`:))` and longer are 😂, `:((` and longer 😢; their brackets open nothing. In `(thanks :))` the last one closes the bracket: `(thanks 🙂)`.

| typed | shown |
|---|---|
| `:)` `:-)` | 🙂 |
| `:D` `:-D` | 😄 |
| `;)` `;-)` | 😉 |
| `:(` `:-(` | 🙁 |
| `:'(` | 😢 |
| `:P` `:p` | 😛 |
| `:O` `:o` | 😮 |
| `<3` | ❤️ |
| `XD` `xD` | 😆 |

A face stands alone, before a space, the end, or one of `. , ! ? …`; those that end in a bracket may follow a word at once (`yes:)`).
The script and `nest.text` have the table each; `tests/smileys_cases.json` holds both to the same answers.
