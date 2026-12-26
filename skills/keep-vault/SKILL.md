---
name: keep-vault
description: Use when the owner wants the vault of a fullcast work (who is who, forms of address, timeline, dated by chapter) created, caught up for volumes annotated before it, merged again after a change, or a line of it corrected, or when `fullcast vault status` reports volumes or extracts to look at.
---

# Keep the vault

The vault is the store of what each chapter establishes about the characters, places, terms and
events of the work, written as one extract per chapter (`vault-store/<vol>/<CC>.md`) and merged
volume by volume, in order. The agents that summarize, annotate and review a chapter read what
the vault knew just before it. You create the vault, catch up the volumes annotated before it,
keep it merged, and correct a line the owner points at. The `fullcast:vault-keeper` agent writes
and merges the extracts; `fullcast` checks and merges. You never delete or rewrite a file of the
store yourself, except the one line of `Fixing a line`, and you never write a merged copy or
`merged.json`.

**Before anything:** the plugin folder is `${CLAUDE_PLUGIN_ROOT}`. Read
`${CLAUDE_PLUGIN_ROOT}/skills/reference/setup.md` and do its checks (the vault does not need the engine). The vault itself is described in `${CLAUDE_PLUGIN_ROOT}/skills/reference/vault.md`.

Launch every agent with the input it states plus the work folder, and tell it the full path of
`fullcast` if it is not on the PATH (setup). Pass `--project <folder>` to each command.

## Creating

`fullcast vault init` creates `vault-store/` with its commented settings (`vault-store/vault.toml`).
From then on a vault exists, and two things change: the agents that summarize, annotate and
review a chapter read the vault's context pack before it, and the review of each volume writes
the extracts of its chapters, which the `fullcast:vault-keeper` merges after the review. If
volumes were annotated before the vault, catch them up first (next section): until they are
merged, the volumes after them cannot enter the vault, though their production goes on.

## Catching up

The volumes read to catch up are those `fullcast vault status` lists under `not merged yet`.
Take them in the order of the volumes: one `fullcast:vault-keeper` per volume, with the input
`<vol> catch-up <CC> <CC>...` (or `<vol> catch-up` alone for all its chapters without an
extract), one after the other, never two at once; the next starts only once the one before
has merged its volume.

**A long volume** is cut into runs of chapters of at most `max_characters` characters of text:
the setting `[catch_up] max_characters` of `vault-store/vault.toml` (150 000 when it is not
set; that file holds settings only, and is the one file of the store you read whole, for any
volume, past the boundary too: it is the only exception to the rule below of opening nothing
under `vault-store/`). Add up the `characters` field of each kept section of
`text/<vol>/chapters.toml`, in order, and start a new run before the total would pass it. One
`fullcast:vault-keeper` per run, with the run's chapters, one after the other; the last one
merges. Never Read `text/<vol>/chapters.toml`, not even in part, whatever the volume: it holds
the book's and the chapters' titles. Search it with the Grep tool, output mode content, no
context lines, pattern `^(number|kept|characters) =`, which prints those lines only.

**After a cut**, `fullcast vault check <vol>` gives the chapters without an extract, one
`missing_extract` line each (for a volume read, `fullcast vault status` lists them too, under
`chapters without extract`): launch only those chapters again, in runs as above.

**The cost.** Before launching, tell the owner how many volumes and runs there are and the
cost: of the order of one Opus agent per volume, run one after the other, for a long time.
Then wait for the owner's yes. Never start a catch-up without it.

**Past the boundary.** Past `read_up_to`, catch up only when the owner asks: the volumes are the
folders of `annotations/` after the boundary, in order, shown as paths only. Such a volume needs
catching up when `vault-store/<vol>/merged.json` is missing: look only whether that file exists,
never open anything under `vault-store/`; `fullcast vault check <vol>` gives its chapters
without extract. Of what the agent says in the end, repeat only its numbers and paths.

What each agent finds inconsistent is not applied: up to `read_up_to`, it is written as
questions in that volume's `volume_review.md` (see `Vault findings` below).

## Keeping it merged

Run `fullcast vault status`. Each of its lines `not merged yet: <n>`, `to merge again: <n>`,
`pending extracts: <n>`, `chapters without extract: <n>` and `recheck: <n>` is followed by
paths; its last line is `past the boundary: upkeep needed` or `past the boundary: nothing to
do`. All its paths are of volumes read. When it prints `unreadable inputs:` with paths (a list
of chapters or an annotation that does not read), the state stops at that volume: run
`fullcast vault check` and tell the owner which file to repair; no agent repairs it.

- A volume listed under `not merged yet`: catching up (previous section), with the owner's yes.
  Its chapters are also listed under `chapters without extract`; nothing else is launched for
  them.
- For each other volume listed under `to merge again`, `pending extracts` or
  `chapters without extract`, in the order of the volumes, one `fullcast:vault-keeper` with the
  input `<vol>`, one after the other: it writes the missing extracts, settles the pending ones
  and merges. A merge can leave later volumes read to merge again: run `fullcast vault status`
  again after each one.
- Never open `vault-store/recheck.tsv`: for the extracts listed under `recheck:` by `fullcast vault status`, launch one `fullcast:vault-keeper` per volume with `<vol> recheck <CC> <CC>...`, and say nothing else about the queue.
- Never name a volume past `read_up_to`: when the last line is `past the boundary: upkeep needed`, launch one `fullcast:vault-keeper` with the single word `upkeep`, with no volume, only when the owner asks, never right after a correction.
- Never show a held line and never open `build/private/vault/held.json`: for each volume listed under `held out of the view:` by `fullcast vault status`, launch one `fullcast:vault-keeper` with `<vol> held`.
- Run `fullcast vault view` after a merge of a read volume that succeeded, never before the merge.
- When `fullcast vault status` prints `view: not checked while a merge runs`, run it again once the merge is over.
  When it prints `view: not checked: an input file does not read`, repair first the files listed under `unreadable inputs:` (above).

Of what each agent says in the end, report the numbers and the paths. Of the `upkeep` agent,
repeat its numbers only, never a path or a volume. Then
`fullcast vault check`: every volume read and the store as a whole; it should show no error.
`fullcast vault merge <vol>` prints its warnings before its `merged <vol>:` line.

## Fixing a line

The owner points at a line of the vault that is wrong. The line carries its date
(`vol03 ch07`), which gives its extract: `vault-store/<vol>/<CC>.md`. Only a volume up to
`read_up_to` is fixed this way. The chapter is read in its text: the annotation's `text`,
`text/<vol>/<CC>.txt`, and the comparison texts of `source/<vol>/`.

1. Find the line with a search for several consecutive words of the line as the note shows it, run so that it prints line numbers only: never the matching lines, never the lines around them.
   For example, with the Bash tool, `grep -n -F -e '<words>' <extract> | cut -d: -f1`.
2. When exactly one line matches, read only that line, with offset and limit: never the whole extract.
   Read the line under it only if a search for `quote:`, again printing line numbers only, gives its number: it is then its `quote:` line.
   When several lines match, search again with more of its words: never read them to tell them apart.
3. Correct it only against the reference text of its own chapter, with its `quote:` line.
   The `quote:` line holds the words of the chapter's text that establish the corrected line; a
   line added or changed in a merged volume without one is refused (`missing_quote`).
4. `fullcast vault merge <vol>`. If the merge refuses, launch the volume's
   `fullcast:vault-keeper` with `<vol>`: it settles what the merge refused, and merges.

A fact that another chapter establishes is written in the extract of that chapter, dated
there, never in the one the owner pointed at; if that chapter is past `read_up_to`, the line is
not changed and you say only that the text of this chapter does not establish it.

## Vault findings

A catch-up writes what it found inconsistent as questions, under a section
`## Vault findings (<date>)` of a volume's `volume_review.md`, with ids `<vol>-V1`, `<vol>-V2`…
Open only the `volume_review.md` of volumes up to `read_up_to`.

1. Gather every question of these sections without an `answer:` line, from every volume read,
   in one sending: one `choice` request on the page (below), or a numbered list in chat without
   the page. Each question stands as written, with its recommendation.
2. Write each answer under its question, as an `answer:` line, as soon as it comes: a question
   is open while it has none, so after a cut nothing is asked twice.
3. Apply each answer:
   - "fix the vault": correct the extract as in `Fixing a line`, against the reference text of
     its own chapter, then `fullcast vault merge <vol>`;
   - "fix the text": hand over to the `listening-feedback` skill, which corrects a line of a
     volume already made; nothing is made again without the owner's yes;
   - "leave it": nothing.

## Moving the boundary

When the owner says a volume is read, change `read_up_to` in `project.toml`, then run `fullcast vault view`.
The view then shows what the volumes now read establish; lines that only a later volume made
suspect may now pass, and their notes appear. Before a first view without a boundary, ask the owner.
Without `read_up_to`, the view shows everything merged.

The view lives in `vault/`, the folder the owner opens in Obsidian. It keeps the owner's own
notes: only the files it generated are rewritten, and a generated file the owner edited is
first copied to `build/private/vault/edited/`.

## Where the user decides

- Before a catch-up, the owner hears its cost and says yes; wait for that yes.
- `read_up_to` moves only when the owner says they have read a volume: only the owner says what
  they have read, never guessed.
- The answers to the `Vault findings` questions are the owner's; never answer one yourself.
- A text fix in a volume already made goes through `listening-feedback`, and is made again
  only with the owner's yes.
- Two entities that may be the same entity: the owner decides; the join is written in the
  extract of the chapter whose text shows it.
- A first view without a boundary (no `read_up_to`) shows everything merged: ask the owner
  before running `fullcast vault view` without a boundary.

## Local page

With the page, follow the request procedure in `${CLAUDE_PLUGIN_ROOT}/skills/reference/setup.md`.
Right after `fullcast request new <file.json>`, run `fullcast request wait <id>` as a
background command, without `--timeout`: the harness tells you when it ends, the moment the
owner submits. Go on with work that does not depend on the answer, or end your turn saying a
request waits in the page; when told, read `fullcast request show <id> --json` before acting.
Never poll in a loop. Where no command can run in the background: `--timeout 60`, or the
owner's word.
Exit 4 from `request wait`: the page hides that request (made before `read_up_to` moved): ask in chat, then close it.
The findings of volumes read go in one `choice` request; write each answer under its question.
Route pending `fullcast remarks list` entries through `listening-feedback`.
Without the page, keep the same stops and ask in chat.

## Spoiler boundary

`read_up_to` in `project.toml` is the last volume the owner has read, and everything you show
is under the owner's eyes. Of a later volume, what you show is numbers and paths only: your
messages, your questions, and what you repeat of an agent or a command. The agents then ask no
question and write their details under `build/private/`, never repeated. `fullcast vault status`
says one bit of the volumes past the boundary; never look for more. The agents' rules are in
`${CLAUDE_PLUGIN_ROOT}/skills/reference/annotation-guide.md`, section 2, and the vault's in
`${CLAUDE_PLUGIN_ROOT}/skills/reference/vault.md`.
