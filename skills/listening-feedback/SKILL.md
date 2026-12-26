---
name: listening-feedback
description: Use when the owner reports something heard in a fullcast audiobook or audition (a word said wrong, a cut or mumbled line, a wrong voice or tone, a sound the voice cannot make, takes that drift), or asks to fix, remember or make a rule from a listening remark.
---

# Sort a listening remark

Each remark is fixed at the level it belongs to, and written where that level lives: one line,
this work, every book in a language, or the engine for every book. A remark fixed at the wrong
level either comes back (a rule treated as one line) or spreads where it does not belong (one
line turned into a rule). The owner's words are the rule: write them, do not widen them.

**Before anything:** the plugin folder is `${CLAUDE_PLUGIN_ROOT}`. Read
`${CLAUDE_PLUGIN_ROOT}/skills/reference/setup.md` and do its check of the `fullcast` command.

## The four levels

Ask of each remark: is it wrong in this line only? in any line of this work? in any book of
this language? in any book at all? The first yes is its level. A remark that mixes two levels
is split.

| Level | Sounds like | Where it goes |
|---|---|---|
| **One-off defect** | one line: a word cut, mumbled, a glitch, a wrong voice or tone in that line, a word said wrong there only | same text, new take: `fullcast produce <vol> --retake <CC>/<id>`. A wrong voice, emotion or text of that line: a row of `annotations/<vol>/<CC>_review.tsv` (format: `${CLAUDE_PLUGIN_ROOT}/skills/reference/formats.md`, section 6; status `accepted`), then `fullcast annotate review <vol> <CC>` and `fullcast produce <vol>` (it remakes that take). A word to say differently in that line only: `pronounce=<written>><spoken>` on its line of `<CC>_decisions.tsv`, then `fullcast annotate apply --force <vol> <CC>` (a deliberate rebuild from the decisions; it drops the review changes, which the next command puts back), `fullcast annotate review <vol> <CC>` and `fullcast produce <vol>` |
| **Rule of the work** | this book or series, whatever the line: how a name is said, who says "you" how to whom, how a character is played | a name's sound: `lexicon.tsv`; a settled choice the agents must apply: `decisions.md`; how the work is read: `listening.md`; a voice or reference: the `cast-voices` skill; an engine setting for this work only: `[engine]` in `project.toml` |
| **Rule of the language** | every book in this language: an interjection, a punctuation, a way of writing a sound the voice cannot make | a proposed change of the repository's language module, `src/fullcast/languages/<code>.py`, written in `proposals.md` |
| **Rule of the engine** | every voice and every language: long takes drift, ends cut, a setting too low | a proposed change of the repository's engine, `src/fullcast/engine/` (settings in `src/fullcast/engine/settings.py`), written in `proposals.md` |

A rule of the work is applied in the project, with the owner's words. A rule of the language or
of the engine is a proposed change of the repository: never edit the installed plugin's files
(they are replaced at each update and untested), and never apply it silently. Write it in
`proposals.md` at the root of the work folder:

```
## <date> <language|engine>: <the rule in one line>
- Heard: <volume, segment ids, what the owner heard>
- Change proposed: <file of the repository and what changes>
- How to check it: <a test, and what to listen to>
- Meanwhile in this work: <a work-level stopgap the owner agreed to, or none>
```

Then tell the owner it is for the fullcast repository. If they keep a clone of it and ask you
to, make the change there, with a test, as that repository asks.

## Applying

- **Find the line.** An instant of the finished book: `fullcast remarks at <vol> <time>` names
  the take heard there. Otherwise the extracts in `build/relisten/<vol>/<CC>/` and
  `build/chapters/<vol>/<CC>.timeline.json` give segment ids; or read
  `annotations/<vol>/<CC>.json` in parts with the file-reading tool.
- **A remark whose take was made again since** (`fullcast remarks list` says "the take was
  made again since this remark", often from the page's "Make it again now"): the owner may have
  heard the new take already. Never retake it blindly: ask the owner whether the new take still
  has the defect, and only then act on the remark or mark it done.
- **After a rule of the work**, lines already made keep the old reading until they are made
  again: `fullcast produce <vol> --dry-run` shows what a change remakes; run
  `fullcast produce <vol>` for the volumes the owner wants redone.
- **A rule about annotation** (address, who speaks, a tone) also concerns the lines already
  annotated. Re-reviewing them costs agent time and can remake audio: ask the owner before
  re-reviewing earlier volumes, and say what a yes redoes (the review of the chapters named,
  then `fullcast produce <vol>`, which remakes only the takes whose line changed, their chapters
  and the book). With a yes, write the rule in `decisions.md` first, then launch the
  `fullcast:volume-reviewer` agent per volume with `<vol> <CC> <CC>...` naming every chapter
  (it reviews again only the chapters its caller names; with `<vol>` alone it skips chapters
  already reviewed) and the new rule in the prompt. For a few known lines, review rows are
  enough. If `vault-store/vault.toml` exists, launch one `fullcast:vault-keeper` with `<vol>`
  for each volume reviewed again, after its volume reviewer.
- **A remark for "every book of the series"** goes into every work folder of the series, if
  the series is split into several.
- **A one-off that comes back** in several lines is a rule: ask the owner.

## Examples

Invented remarks, one per level:

- **One-off defect.** "Chapter 07, the line where Ilse calls the guard: the last word is cut."
  Find its id (`0042`), then `fullcast produce vol03 --retake 07/0042`.
- **Rule of the work.** "Brann is said 'Brane'; it should rhyme with 'gran'." A line in
  `lexicon.tsv` (`\bBrann\b`, a tab, a spelling tried by ear), then `fullcast check vol03` and
  `fullcast produce vol03`. To choose a respelling, run `fullcast lexicon try`: in the page
  the owner sees the spellings, hears one sound per spelling (its takes one after the other)
  and ticks those said right; a spelling is right only if every take in its sound is (the
  voice does not say a spelling the same way each time). Add the chosen line only after the
  owner's answer;
  `--expect "n a ʃ i"` marks the takes where those phonemes are heard, a hint for you that
  the owner is not told before answering. For a word
  of another language, `fullcast lexicon respell --from <code> <word>` proposes a spelling to try.
- **Rule of the language.** "In French, 'Pfff' is read letter by letter, in every book." An
  entry in `proposals.md` naming `src/fullcast/languages/fr.py` (its interjection rules);
  meanwhile, if the owner agrees, a `lexicon.tsv` line in this work.
- **Rule of the engine.** "Any take over about 15 s speeds up and goes flat, whatever the
  voice." An entry in `proposals.md` naming `src/fullcast/engine/` (how text is cut into
  takes), with the segment ids heard.

## Where the user decides

- The level, when it is not clear: ask "only here, in this whole work, or in every book?".
- Every rule written in `decisions.md`, `listening.md`, `lexicon.tsv` or `project.toml`: the
  owner's words, never widened.
- The owner agrees to every entry of `proposals.md` and any stopgap in the work.
- The owner decides whether earlier volumes are re-reviewed and whether volumes already made
  are made again.

## Local page

When `project.toml` has an `[audiobookshelf]` table, first run `fullcast remarks bookmarks`,
which makes remarks of the bookmarks the owner left while listening (never ask for its token in
chat: the message says where the owner sets it).
Start with pending remarks, including refusals of voices. Match each id to its volume and
voice or chapter and segment. Sort it at one of the four levels above. For a comparison use
`listen` with labelled variants and `blind` when the labels would bias the choice. Read the
submitted key and defects by label before selecting a take. Use `choice` for a proposed rule.
Run `fullcast remarks done <id>` only after handling that remark. Keep unresolved ids pending.

With the page, follow the request procedure in `${CLAUDE_PLUGIN_ROOT}/skills/reference/setup.md`.
Right after `fullcast request new <file.json>`, run `fullcast request wait <id>` as a
background command, without `--timeout`: the harness tells you when it ends, the moment the
owner submits. Go on with work that does not depend on the answer, or end your turn saying a
request waits in the page; when told, read `fullcast request show <id> --json` before acting.
Never poll in a loop. Where no command can run in the background: `--timeout 60`, or the
owner's word.
Exit 4 from `request wait`: the page hides that request (made before `read_up_to` moved): ask in chat, then close it.
Past `read_up_to`, or with no volume while it is set, a request must be `anonymous` to show
on the page (`request new` refuses it otherwise): check that nothing in it tells the story,
or ask without the page.
Route pending `fullcast remarks list` entries through `listening-feedback`.
Without the page, keep the same stops and ask in chat.

## Spoiler boundary

`read_up_to` in `project.toml` is the last volume the owner has read. Past it, the owner
listens to anonymous files and what you show is numbers and paths only: segment ids, chapter
numbers, file paths; details from `fullcast` are under `build/private/`, never repeated.
Nothing about a later volume goes into `decisions.md`, `listening.md` or `proposals.md` beyond
ids and counts. The agents' rules are in `${CLAUDE_PLUGIN_ROOT}/skills/reference/annotation-guide.md`,
section 2.
