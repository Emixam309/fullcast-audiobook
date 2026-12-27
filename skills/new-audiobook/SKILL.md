---
name: new-audiobook
description: Use when the owner wants to start a full-cast audiobook from a book (an EPUB) with fullcast, or to add a new volume of a series to an existing fullcast work folder.
---

# Start an audiobook

A work is one folder per book or series: `fullcast new` creates it, `fullcast import` turns an
EPUB into chapter texts. You run the commands and fill only what the owner tells you; the
owner decides what is theirs to decide. This skill ends when the text of a volume is ready;
`produce-volume` takes it from there.

**Before anything:** the plugin folder is `${CLAUDE_PLUGIN_ROOT}`. Read
`${CLAUDE_PLUGIN_ROOT}/skills/reference/setup.md` and do its check of the `fullcast` command (the engine is not
needed yet).

## Steps

1. **Ask** (one message): the work folder, the title, the author, the language of the book
   (`fullcast new --help` lists the codes), whether it is a single book or a series, and how
   far the owner has read this work: the last volume read, or none (the spoiler boundary). Ask
   even when the conversation seems to say it; never assume.
2. `fullcast new <folder> --title "<title>" --language <code> --author "<author>"`,
   with `--single-volume` for a single book (a tale, a standalone novel): the page and the
   finished book then name no volume; commands and folders still say `vol01`.
   An existing work: skip this step and check it with `fullcast status --project <folder>`;
   a single book without the setting: add `single_volume = true` under `[project]`.
3. Write the boundary under `[project]` in `project.toml` (the line is there, commented):
   `read_up_to = "vol03"` for the last volume read; `read_up_to = "vol00"` if the owner has
   read none of it (every volume is then hidden). Leave it out only if the owner has read
   every volume, including those to come. A single book is one volume, `vol01`: read in
   full, `read_up_to = "vol01"` (it then still hides a sequel added later as `vol02`); not
   read, `read_up_to = "vol00"`.
4. Copy the EPUB into the work's `source/` folder, then import that copy (a book inside the
   work is recorded by a path relative to it, so the folder can move):
   `fullcast import --project <folder> <folder>/source/<book>.epub <volNN>` (the EPUB path is
   read from the current folder). Volumes are named `vol01`, `vol02`... in reading order.
   Always put, in the same message that reports the import, the table of sections that
   `fullcast import` prints, as it prints it: kept and left out, with their reasons (titles
   only up to `read_up_to`). Go on without waiting unless a choice looks doubtful (a
   prologue or an afterword left out, a table of contents kept): then ask, and edit `kept`
   in `text/<volNN>/chapters.toml` only as the owner says.
5. Create `characters.json` with `{"characters": []}` if it does not exist. `fullcast new`
   does not write it, on purpose: until the file exists, `fullcast annotate validate` checks
   no voice name. From now on it does: the summarizer agent adds the speakers it meets, before
   any annotation. The owner later sets who is `main`, and the `narrator` character only if
   one of the characters tells the book (`cast-voices`).
6. Tell the owner which project files are theirs (below), what each is for, and that
   `produce-volume` is next (it leads the volume to its m4b and calls `cast-voices` for the
   voices on the way). If the owner asked you to go further, go on with that skill: its
   agents summarize, annotate and review the text.

## The owner's files

Explain them once; fill one only with the owner's own words.

| File | For |
|---|---|
| `decisions.md` | choices settled once (how a name is written, who says "you" how): the agents apply them and never ask again |
| `listening.md` | rules drawn from listening to this work (the `listening-feedback` skill writes them) |
| `lexicon.tsv` | respellings so the voice says a name right (see `${CLAUDE_PLUGIN_ROOT}/skills/reference/checks.md`) |
| `nuances.tsv`, `cast.json`, `characters.json` | the voices: see the `cast-voices` skill |
| `source/<vol>/<CC>_<lang>.txt` | optional: the original or another translation of a chapter, for the reviewers |
| `covers/<vol>.jpg` | optional: the volume's cover, put in its m4b |
| `project.toml` | `read_up_to`; `output_dir` to copy each finished m4b to a library; `[text] numbers`; `[audiobookshelf]`; engine and GPU settings (each key: `${CLAUDE_PLUGIN_ROOT}/docs/settings.md`) |

The formats are in `${CLAUDE_PLUGIN_ROOT}/skills/reference/formats.md` and
`${CLAUDE_PLUGIN_ROOT}/skills/reference/casting.md`.

## Where the user decides

- The work folder, title, author, language and `read_up_to` (how far the owner has read): asked,
  never guessed.
- The sections to keep: show `text/<vol>/chapters.toml` (kept or not, and why) and ask when a
  choice is in doubt.
- Everything written in `decisions.md`, `listening.md` and `lexicon.tsv`: the owner's words.

## Local page

Keep the opening questions in chat until the folder and reading boundary exist. If the owner
uses the page, group doubtful sections of a readable volume in a `choice` request. Use the
section numbers as item ids and explicit keep or omit options. Apply only answered choices
to `kept` in the chapter table. Past the boundary stick to the numbered import report.

With the page, follow the request procedure in `${CLAUDE_PLUGIN_ROOT}/skills/reference/setup.md`.
Right after `fullcast request new <file.json>`, run `fullcast request wait <id>` as a
background command, without `--timeout`: the harness tells you when it ends, the moment the
owner submits. Go on with work that does not depend on the answer, or end your turn saying a
request waits in the page; when told, read `fullcast request show <id> --json` before acting.
Never poll in a loop. Where no command can run in the background: `--timeout 60`, or the
owner's word.
Exit 4 from `request wait`: the page hides that request (made before `read_up_to` moved): ask in chat, then close it.
Route pending `fullcast remarks list` entries through `listening-feedback`.
Without the page, keep the same stops and ask in chat.

## Spoiler boundary

`read_up_to` in `project.toml` is the last volume the owner has read. For a later volume (or
one whose number cannot be compared with it), what the owner sees is numbers and paths only:
your messages, your questions, and any command output you show. Do not list its chapter titles
or read its text; show the import's table, which `fullcast import` then prints without the
titles, and where the file is. `fullcast`
hides the details itself and writes them under `build/private/`. The agents follow the same
rules, written in `${CLAUDE_PLUGIN_ROOT}/skills/reference/annotation-guide.md`, section 2.

## Never

- Summarize, annotate or review the text yourself: that is the plugin's agents' work, led by
  `produce-volume`.
- Fill `decisions.md`, `lexicon.tsv` or `cast.json` from your own reading of the book.
