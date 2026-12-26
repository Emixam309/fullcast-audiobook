# The vault: what each chapter establishes, dated

The vault of a work holds its characters, places, terms and events, each fact dated by the
chapter that establishes it. The plugin's agents read it before they annotate or review a
chapter, as it stood before that chapter; the owner reads it in Obsidian, limited to the
volumes they have read (`read_up_to` in `project.toml`). Every example on this page is
invented.

## Folders

| Folder | What it holds | Who opens it |
|---|---|---|
| `vault-store/` | the store: one chapter extract per chapter, their merged copies, the settings, the salt of the handles, the re-check queue | the tool and the plugin's agents, through the tool; not the owner |
| `vault/` | the reading view, and nothing else | the owner, in Obsidian |
| `build/private/vault/` | what the tool serves to the agents (it holds text of the work; recomputed at will) | the agents |

Files of the store (`vol03`, chapter `07`):

| File | What it holds |
|---|---|
| `vault-store/vault.toml` | the settings, all optional; its presence says a vault exists |
| `vault-store/handles.key` | the salt of the handles: random, no word of the work |
| `vault-store/recheck.tsv` | extracts to check again against their text: volume, chapter, volume that asks; nothing else |
| `vault-store/vol03/07.md` | the chapter extract the agents write and correct |
| `vault-store/vol03/merged/07.md` | the merged copy: what the readers (the view, the context packs) read |
| `vault-store/vol03/merged.json` | the state of the volume's merge: numbers and fingerprints only |
| `build/vault/lock` | the lock taken by the commands that write the vault |

No file or folder name of the store comes from the work: listing `vault-store/` tells nothing
of the story. Nothing is left out of git: the store is durable, like `annotations/`.

**Open `vault/` in Obsidian, and that folder alone.** Opening the work's folder, or
`vault-store/`, would index the store with everything it holds, volumes past `read_up_to`
included, in Obsidian's search, file picker and graph. Do not open the folder that contains
the work either.

A handle is eight hexadecimal characters that name an entity on a command line or in a file
name without a word of the work: a fingerprint of its type and first name, salted by
`handles.key`, so it cannot be computed back from a name.

## Creating the vault

```
fullcast vault init --project <folder>
```

It creates `vault-store/` with a commented `vault.toml`, the salt and an empty
`recheck.tsv`, and prints `vault created: vault-store`. Run again, it changes nothing (the salt
is never rewritten) and prints `vault already exists: vault-store`. It writes nothing outside
`vault-store/`. Exit code 0 in both cases.

## Settings (`vault-store/vault.toml`)

Every key is optional; an unknown table or key, or a value of another type, is an error.

| Table | Key | Default | What it sets |
|---|---|---|---|
| `[context]` | `max_chars` | 12000 | size of the context pack an annotator reads, in characters |
| `[context]` | `reviewer_max_chars` | 20000 | size of the context pack a reviewer reads |
| `[context]` | `status_lines` | 3 | latest status lines of each character |
| `[context]` | `identity_lines` | 2 | latest identity lines of each character, after the first |
| `[context]` | `speech_lines` | 3 | latest lines on how each character speaks |
| `[context]` | `relation_lines` | 2 | latest relation lines of each pair of characters |
| `[context]` | `recent_lines` | 8 | latest time markers and events |
| `[context]` | `not_included_max` | 60 | entities left out of the pack listed one by one; beyond, a count |
| `[context]` | `reviewer_fact_lines` | 3 | latest facts of each entity in a reviewer's pack |
| `[view]` | `summaries` | true | true: a volume's note takes up the story of the volume and chapter summaries; false: no borrowed text |
| `[catch_up]` | `max_characters` | 150000 | characters of chapter text one agent reads when it catches up volumes annotated before the vault |

An example:

```toml
[context]
max_chars = 9000

[view]
summaries = false
```

## The chapter extract

A chapter extract (`vault-store/vol03/07.md`) says what one chapter establishes: one section
per entity the chapter names, one fact per line. Its reader is strict: at the first error it
refuses the whole file, and it names every problem with its line and code, never with a word of
the extract.

```markdown
---
format: 1
volume: vol03
chapter: "07"
mode: review
---

## Maren | character
aliases: the girl; Maren of the Weir
- age: about ten
  quote: she had turned ten that spring
- status: lives at the weir with [[Tobin]]
- address > [[Tobin]]: uncle
- relation > [[Tobin]]: her uncle, who takes her in after the [[Greywater Flood|flood]]
- speech (deduced): short sentences; never names her mother

## Tobin | character
- identity: the weir-keeper of [[Saltmere]]

## Hale | character
voice: The hooded man
- identity: the man who walked [[Maren]] home; he gives his name at the weir

## The ferrymen | character group
voice: Ferrymen

## Saltmere | place
- identity: a hamlet on the estuary, a day from the market town

## Greywater Flood | event
- time: the autumn Maren is ten
- identity: the tide takes the low houses
- with > [[Maren]]
- with > [[Tobin]]

## Tidebell | term object
- identity: a bell said to call the tide back

## @chapter
unnamed: Crowd
- time: three days after the flood

## @identity
- rename: [[The hooded man]] > [[Hale]]
```

**Header.** Between two `---` lines, exactly these four keys, once each: `format: 1`;
`volume`, the volume of the path; `chapter`, the chapter of the path, between double quotes;
`mode`, `review` once a chapter reviewer has been over the extract, `catch-up` otherwise. Any
other key is refused.

**Sections.** `## <name> | <type>[ <kind>]`, one per entity and per extract.

- Types: `character`, `place`, `term`, `event`.
- Kind, optional: for a `character`, `group` (a group of extras); for a `term`, one of `group`,
  `object`, `title`, `creature`, `practice`, `concept`, `other`. No other type takes a kind.
- The name is the one the text gives the entity in this chapter. Two names are the same when
  they are equal after Unicode normalisation (NFC); case counts. A name is never empty, holds no
  `|`, `[[` or `]]`, and does not start with `@`.
- `aliases: <name>; <name>`, optional: the other names this chapter uses.
- `voice: <voice>; <voice>`, optional, in a `character` section only: the voices of the
  chapter's annotation that this entity speaks with, when a voice is not named like the
  section. A technical key, never shown.
- `aliases:` and `voice:` come right after the title, before any fact, once each.
- A section may hold no fact: it says only that the chapter names the entity.

**Facts.** One per line: `- <facet>[ > [[Target]]][ (deduced)]: <text>`. The text holds on one
line; only its first `: ` separates, so it may hold colons. It may link other entities with
`[[Name]]` or `[[Name|shown text]]`.

| Type | Facets |
|---|---|
| `character` | `identity`, `age`, `status`, `place`, `relation`, `address`, `speech`, `fact` |
| `place` | `identity`, `status`, `place`, `relation`, `fact` |
| `term` | `identity`, `status`, `relation`, `fact` |
| `event` | `identity`, `time`, `place`, `with`, `fact` |
| `@chapter` | `time` |

- `relation`, `address` and `with` need a target; a target is never the section itself.
  `address` goes from a character to a character: the form of address, in a word or two.
- `with` names a participant of an event; it is the only facet that may go without text
  (`- with > [[Maren]]`).
- `(deduced)` marks what the text does not say in so many words; the line gives the reasoning.
- `  quote: <words>`, indented, may follow a fact, an `aliases:` line or an identity line, once:
  words copied from the chapter's reference text. It is never shown.

**`## @chapter`**: the chapter's own time markers (`time` facts) and, right after the title,
once, an optional `unnamed: <voice>; <voice>`: the voices of the annotation that no named
entity speaks with in this chapter (a crowd, a cry without author).

**`## @identity`**: `- rename: [[Old]] > [[New]]` (from this chapter on, the entity called
`Old` is called `New`) and `- same: [[A]] = [[B]]` (from this chapter on, two known entities
are one, called `B`).

**Rule of closure.** Every `[[Name]]` of an extract, target or link in a text, is the title of
a section of the same extract. The only exception is the left-hand name of a `rename` or a
`same` line; its right-hand name must have its section in the extract.

## Entities over time

Everything is dated, names too: the name of an entity, its aliases and its kind are those
known at the chapter of the extract. The extracts are read in the order of volumes and
chapters; at a given chapter, the known entities are those of the chapters before it.

**How a title finds its entity.** A section title designates, in this order:

1. the renamed entity, when a `rename` line of the same extract has the title as its
   right-hand name;
2. else the entity whose name of the moment it is;
3. else the entity that bore that name before (before a `rename`, or on the left of a `same`):
   accepted, with the warning `former_name`;
4. else a new entity, seen here for the first time.

A name borne once belongs to its entity for good: it never serves another. An alias never
designates a section, since an alias may be shared: a title equal to a known alias makes a new
entity, with the warning `possible_duplicate`. That warning also goes to a title that makes a
new entity when its name and a name of a known entity (of the moment or former), or another
title of the same extract, differ only by case, have the same words once accents are set
aside, or are the same once a leading article is taken off (in a language whose module knows
its articles: `le`, `la`, `les`, `l'` in French). A name with a first word that is not an
article taken off is not a possible duplicate (`Old Tobin` and `Tobin`).

**Homonyms.** When two entities would bear one name, the one that appears later takes a
precision in brackets (`Tobin (ferryman)`); the name of an older entity never changes because
of a later volume.

**`rename`.** `- rename: [[Old]] > [[New]]`: `Old` is a name, before this chapter, of a known
entity of the same type as the section `New`, and `New` is not a name another entity bears or
bore. The section `New` is that entity; from this chapter on it is called `New`, and `Old`
becomes an alias dated by the `rename` line.

**`same`.** `- same: [[A]] = [[B]]`: two entities of the same type, both known before this
chapter, are one from this chapter on. The name `B` is kept, `A` becomes an alias dated by the
`same` line, the older facts of both come together, and both handles lead to the one entity.
Before this chapter, nothing changes: two entities. When the name revealed is new, it is a
`rename`. In the extract that holds the `same`, the left-hand name already belongs to the
right-hand entity: the section `B` may list `A` among its aliases.

**State after the last extract.** The tool reads the extracts in order and holds the entities
as they stand after the last one read. What a reader sees before a chapter is what the tool
holds when it has not read that chapter, nor any after it; it is never had by filtering the
dates of a later state. After a `same`, what the kept entity inherits (the aliases, facts and
mentions of the other) keeps its own chapter and line, earlier than the `same`; it also
inherits the other's `first` appearance and its rank in the order of entities, when they are
earlier. A kind is not
dated: it is the first explicit one.

**Kinds.** An absent kind means no opinion: the entity keeps the kind of its first explicit
declaration. Another type, or another explicit kind, is `type_conflict`; to change a kind,
correct its first declaration.

**Handles.** A handle is computed from the type and the first name of the entity, salted by
`handles.key`. When it is already taken, it is lengthened one character at a time, so the
same extracts always give the same handles. It does not change when the entity is renamed;
after a `same`, both handles lead to the one entity. It can change only when an earlier volume,
merged afterwards, shows the entity sooner under another name: it is never kept anywhere but
in private files the tool computes again.

**Who carries a voice.** In a chapter, a voice of the annotation is carried, in this order, by
the section that names it in `voice:`, else by the section titled like the voice, else by the
entity that carried it last, when that entity has a section in the extract: a voice carried
once stays with its entity, renamed or joined, without repeating `voice:`. Only a `character`
section carries a voice; a voice in `unnamed:` has no carrier. A voice carried by another
entity than in an earlier chapter is the warning `voice_two_entities`; it is printed on the
line of the new carrier's title.

**Forms of address.** For each pair of characters and each way, the latest `address` fact is
the form of the moment; a new form (other words, case aside) is the information
`address_change`, to confirm. When a `same` joins two pairs, the more recent of their forms
holds.

## Names come from the text

An extract says only what the text of its chapter establishes. Two checks compare it with that
text: the names it introduces, and its `quote:` lines.

**The reference text of a chapter** is made of three parts, read in this order:

1. the reviewed text: the `text` of the segments of `annotations/<vol>/<CC>.json`, in order,
   when that file exists. A text correction accepted in review lives there, not in `text/`;
2. the imported text, `text/<vol>/<CC>.txt`;
3. the volume's comparison texts: `source/<vol>/<CC>_<lang>.txt` and `source/<vol>/<lang>.txt`.

A name or a quote is found when it is in one of the parts.

**Comparison by tokens.** The text and the name are cut into words by the work's language
module: case is ignored, accents are kept, and all punctuation separates words, apostrophes and
hyphens included. The words looked for must follow each other within one part, never across
two. Quote marks, non-breaking spaces and typographic apostrophes therefore do not count.

**Which names are checked.** Each name an extract introduces: the title of a new entity, the
right-hand name of a `rename`, an alias the entity did not have yet. A name introduced by an
earlier chapter is not checked again, even when this chapter does not use it: a section that
designates a known entity by its name of the moment or a former name introduces nothing.

- **A precision in brackets** at the end of a name, written to tell two entities apart, is set
  aside: `Ferryman (north bank)` is checked on `ferryman`.
- **No inflected form**: write a name as the text writes it. If the text only says "the
  ferrymen", the section is `The ferrymen`, not `Ferryman`.
- **A name without its article.** Since the apostrophe separates words, a name written with an
  elided article (`L'Estuaire`) is only found where the text has that same article; the name
  without the article avoids the refusal.
- **A name missing from the text** is the error `name_from_cast` when its words are a `name` or
  an alias of `characters.json` (a voice, learned perhaps in a later volume), whatever the type;
  else `name_not_in_text`, an error for a `character`, a `place` or a `term`, which the text
  always names in words, and a warning for an `event`, whose name is often a label. Neither
  line holds the name.

**A voice the text does not name** (extras, a crowd): the section takes the text's words
(`The ferrymen`) and the voice goes in its `voice:` line; when the text names nobody, the voice
goes in `unnamed:` and has no section. Every voice of the chapter's annotation but `narrator`
is carried by a `character` section or declared `unnamed:`, once. A problem of a voice
declared in `voice:` is printed on the line of its section's title; one of a voice in
`unnamed:`, or of a voice nothing carries, on the whole file.

**Quotes.** A `quote:` line holds at least four words, copied from the chapter's reference
text, that follow each other in one of its parts. A quote copied from a comparison text, or
from a sentence corrected in review, is accepted.

## Writing an extract

An extract is written by the agent that reads the chapter: the chapter reviewer in review,
the vault keeper in catch-up. Its readers are the agents that annotate and review the chapters
after it: what the extract leaves out, their context pack lacks.

**What to record.**

- **Every entity the chapter names** has its section, even without a fact: a character only
  mentioned in passing, a place, a term, an event. When in doubt about an entity, record it.
- **The facts that establish or change a state**: identity, age, status, place, relation,
  the definition of a term, an event and who took part (`with`), a time marker. A state that
  changes is written as a change at this chapter (`- status: marries [[Tobin]]`), never as a
  timeless truth (`- identity: Tobin's wife`).
- **Forms of address, always.** For each pair of characters who speak to each other in the
  chapter, an `address` fact each way: the form actually used, in a word or two (familiar or
  polite, a title, a first name, a nickname). Give it a `quote:` when it first appears and when
  it changes; a change is a new `address` fact at the chapter where it happens, never a
  correction of the old one. The context pack shows the form of each pair as of the chapter,
  since when, and the one before: that is how an annotator knows which form to keep.
- **How a character speaks**: `speech` facts (level of language, how they refer to themselves
  and call others, a habit of speech, an accent the text describes), when the chapter shows it.
  A voice is cast and a line is read from them.
- **Time markers, always quoted.** Each `time` fact (the chapter's own under `## @chapter`, or
  an event's) carries a short `quote:` line: the words of the text that date it.
- **No narration**: the chapter summary tells the story. About a hundred lines at most.

**Where names come from.** From the text of this chapter, as it writes them: never from
`characters.json` (which may hold a name learned in a later volume) nor from `lexicon.tsv`
(spellings made for pronunciation). An event too is titled with words of the text whenever
possible: a label the text does not use would be held out of the view as soon as a later
volume uses it. Other names, nicknames and titles of the chapter go in `aliases:`. An identity
the text still hides is not revealed: write what the chapter shows, and the `rename` or `same`
at the chapter that reveals it.

**Nothing from elsewhere.** Only what the reference text of the chapter and the project's
comparison texts establish: no later chapter, no adaptation, no outside knowledge. What the text
does not say in so many words carries `(deduced)`, and the line gives the reasoning
(`- age (deduced): about twelve, two years younger than [[Maren]]`).

**An extract that exists** (a catch-up, an earlier review, the owner's correction) is
completed, not rewritten: read it in full first, remove a line only when the text contradicts
it, and say so in your notes. In a volume already merged, each line you add or change carries
its `quote:` line, or the merge refuses (`missing_quote`); a line removed, or a section only
retitled, needs none.

**In review.** When a vault exists, the chapter reviewer writes the extract of its chapter
after its review rows and notes, with the context pack `--for reviewer` in hand: it records
what is above, does not discover again what the pack knows, and does not contradict it without
the text. It opens nothing else under `vault-store/` than its own extract, and only looks
whether its merged copy `vault-store/<vol>/merged/<CC>.md` exists (then each line added or
changed carries its `quote:`). It runs `fullcast vault check <vol> <CC>` until no error is
left, and settles the `name_from_cast` and `name_not_in_text` warnings too, which the volume's
merge refuses, except for a name an earlier chapter of the volume introduced. What it finds at
odds with the pack goes under `Vault` in `<CC>_review_notes.md`, each with one recommendation:
correct the text (a review row), write in this extract what the chapter newly establishes,
check again the extract of another chapter (its volume and chapter only, a row the vault keeper
adds to `vault-store/recheck.tsv`), or a question for the owner. Past `read_up_to`, that
heading gives a count, the details go to the reviewer's private file, and of the extracts to
check again it says only how many. It never merges and never writes another chapter's extract.

**Two things the checks do that are easy to misread.**

- A volume's whole comparison text, `source/<vol>/<lang>.txt`, counts for each of its
  chapters. A name that only a later chapter of the same volume teaches therefore passes the
  name check when that file exists; it never does across volumes. Write a name in the
  chapter's extract only when this chapter's text gives it.
- Where to read a problem: a check line without a line number is the whole file (a voice
  without a section, a voice of `unnamed:`); `bad_quote` is printed on the line after the one
  the quote goes with.

## In a production

With a vault (`vault-store/vault.toml` exists), the production of a volume fills it without a
step of its own; without one, nothing of this happens and the production is the same.

- **Who writes.** In the review, each chapter reviewer writes the extract of its chapter and
  lists under `Vault`, in its notes, the gaps between the chapter and its context pack (see
  "Writing an extract", "In review"). The volume reviewer decides those items like its other
  notes, puts the questions they raise and the extracts to check again (volume and chapter
  only) in a `Vault` section of `volume_review.md`, and writes no extract.
- **Who merges.** One `fullcast:vault-keeper` with `<vol>`, launched by the `produce-volume`
  skill once the review is done and the owner's answers are applied: it writes the extracts of
  the chapters reviewed before the vault existed, carries into the volume's extracts what the
  review changed, adds the doubts about other volumes to `vault-store/recheck.tsv`, checks the
  volume and runs `fullcast vault merge <vol>`. It is the only agent that merges. After a new
  review that follows a listening remark, the `listening-feedback` skill launches it the same
  way, after the volume reviewer. On resuming a production, a volume whose review is complete
  and whose `merged.json` is missing, or that `fullcast vault status` lists as not merged, to
  merge again, with pending extracts or with chapters without extract, gets that keeper again.
- **An earlier volume not merged.** The merge refuses (`out_of_order`) and the keeper says so;
  the production goes on all the same, through the checks, the generation and the book: the
  vault never stops a production. The owner is told at the end and offered a catch-up (the
  `keep-vault` skill), which fills the earlier volumes in order.
- **Upkeep at the start of a volume not read.** Before the summaries of a volume past
  `read_up_to`, `produce-volume` runs `fullcast vault status`; when its last line is
  `past the boundary: upkeep needed`, it launches one `fullcast:vault-keeper` with the single
  word `upkeep`, without a volume, so that the context packs of the new volume do not stop
  before a volume to merge again. The owner is never told which volumes; the keeper gives
  numbers only. Upkeep merges again, settles pending extracts and the requests of the queue; it
  never catches up a volume never merged, which needs the owner's yes.

## Commands

```
fullcast vault check [<vol> [<CC>]] --project <folder>
fullcast vault merge <vol> --project <folder>
fullcast vault status --project <folder>
fullcast vault show <name-or-handle> [--as-of <vol> [<CC>]] --project <folder>
fullcast vault view --project <folder>
```

Without a vault, all five refuse: `error: no vault in this project: run fullcast vault init`,
exit code 1. Every line they print is a number, a code or a path, never a word of an extract.
`fullcast vault view` writes the reading view (see "The reading view" below).

**`fullcast vault check`** writes nothing but the private upkeep file. It prints one line per problem,
`<path>:<line>: <severity> <code>` (with a count after the code for the lines that count), then
`<n> errors, <n> warnings`; exit code 1 when there is an error.

- `check <vol> <CC>`: one working extract alone, against the volumes merged before its volume.
  `name_from_cast` and `name_not_in_text` are only warnings here, and `out_of_order` too: a
  chapter reviewer is never stopped by a vault that lags behind.
- `check <vol>`: the whole volume, as a merge would check it (a dry run), with `out_of_order`,
  `missing_extract` and `unexpected_extract`, and a `needs_merge` error on each merged copy that
  no longer reads as an extract (merge that volume again).
- `check` alone: each merged volume up to `read_up_to`, then the lines of the store as a whole:
  `pending`, `needs_merge` and `recheck` for the volumes read, and a single `upkeep` line, with
  no number, when a volume past the boundary needs upkeep; then the checks of the view
  (`store_opened`, `view_ahead`, `view_stale`, `view_held`, see "The reading view"). A volume
  past the boundary is checked by naming it.

**`fullcast vault merge <vol>`** merges a volume, all or nothing, and only in order: every
earlier annotated volume must be merged (`out_of_order`, with the number of those that are
not, and the paths of those read). `out_of_order` without a number means that an earlier volume
changed while the merge was checking: nothing was written, run it again. On a refusal it prints
the problem lines and the counts, writes nothing, exit code 1. On success:

```
merged vol03: 7 extracts, 12 entities, 85 facts
later volumes: 1 still merged, 1 to merge again
  vault-store/vol04/merged.json
```

The second line comes only when later volumes exist up to the boundary, and it speaks of them
alone: of the volumes past the boundary the merge says nothing, not even when one of their
inputs does not read. A later merged volume is checked again in silence after the merge; one
that no longer passes, and those after it, are to merge again.

**To merge again** has one sense, the same in `status`, in the `later volumes` line of `merge`
and in the upkeep file: the merged state of the volume no longer holds (an earlier volume was
merged again, a copy changed), or a chapter of its merged table is no longer kept or no longer
annotated (its copy is still read until the next merge). A volume whose chapters all left the
annotation leaves the vault: the volumes after it are to merge again, and so is it as long as
its copies remain. Merging it removes them.

**`fullcast vault status`** prints, in this order:

```
vault: vault-store
boundary: vol02
merged: 2 volumes
not merged yet: 0
to merge again: 1
  vault-store/vol02/merged.json
pending extracts: 1
  vault-store/vol01/02.md
chapters without extract: 0
recheck: 0
held out of the view: 1
  vault-store/vol01
view: fresh
past the boundary: nothing to do
```

`merged` counts the volumes read; `not merged yet` lists the volumes read never merged;
`pending extracts`, the working extracts that differ from their merged copy, or that have none
yet (a chapter annotated since the merge); `chapters without extract`, the kept and annotated
chapters with no working extract; `recheck`, the extract named by each request that can be
treated; `held out of the view`, the number of lines the guard holds, then the path of each
volume read that has some (its `fullcast:vault-keeper` treats them, entry `held`); `view:`
`fresh`, `stale` or `none` (no view yet). `status` rewrites `build/private/vault/held.json` for
that agent. The last line is `past the boundary: upkeep needed` or
`past the boundary: nothing to do`.

**The view while a merge runs.** `status` and `check` compute the view without the lock, then
try it once, without waiting. When a merge or `vault view` holds it, or a merge ran while they
computed, the lines of the view (in `status`) or its checks (in `check`, before the counts) are
replaced by the single line `view: not checked while a merge runs`, and `held.json` is not
written: no passing `view_stale` or `view_held`. When an input of a volume read does not read,
the line is `view: not checked: an input file does not read`. The rest of the output and the
exit code do not change.

The voices of a chapter are read in its annotation at each reading: an annotation changed
after the merge changes who carries a voice, without putting anything "pending".

**The re-check queue** (`vault-store/recheck.tsv`): one request per line, the volume and
chapter of the extract to check again and the volume that asks, separated by tabs. A request
between two volumes read can be treated, and counts under `recheck`. One that names a volume
past the boundary counts in that volume's upkeep. One asked by a volume past the boundary about
a volume read counts nowhere until the boundary reaches the volume that asks: counting it would
say that an unread volume doubts a read one. A line that holds anything else is a `bad_line`
error at its number, without its words.

**Upkeep past the boundary.** `status` and `check` say one bit of the volumes past the
boundary, upkeep needed or nothing to do, never a number nor a volume: a count, or which volume
broke, would tell what an unread volume holds. The reasons, volume by volume (`unmerged`,
`needs_merge`, `pending`, `missing`, `recheck`, `input`), go to the private file
`build/private/vault/upkeep.json`, for the agents that keep those volumes.

**Inputs that do not read.** A list of chapters (`text/<vol>/chapters.toml`) or an annotation
that does not read stops the state at its volume: no reader goes through it. `status` then
prints `unreadable inputs: <n>` and the path of each file, right after the boundary, and its
other lines speak of the volumes before it only; when volumes exist past the boundary, the last
line says `upkeep needed`: they were not looked at. `check` gives `<path>: error bad_line`,
without a line number (the whole file). `check <vol>`, `check <vol> <CC>` and `merge <vol>`
look first at the volumes up to `<vol>`, and give that line without writing anything. Past the
boundary, only the list of chapters is looked at, and nothing of it is named: it is the upkeep
bit, with the reason `input`; a command on another volume past the boundary names nothing of
it either, only a count on its own volume (`vault-store/vol05: error bad_line 1`).

`missing` is a merged volume past the boundary with a kept and annotated chapter that has no
working extract (annotated or cut out since the merge).

## The reading view

```
fullcast vault view --project <folder>
```

It writes `vault/`, the folder the owner opens in Obsidian: `Index.md` (how far the view goes,
counts, links to the volumes), `Timeline.md` (time markers and events, in reading order), one
note per volume under `Volumes/`, and one note per visible entity under `Characters/`,
`Places/`, `Terms/` and `Events/`. Every generated note bears `generated: fullcast` in its
header. `vault/.fullcast-view.json` is the manifest: the boundary used, the last volume merged
that the view covers, the hashes of the merged copies read and of the files written.

**What it never shows.** The view is composed from the merged copies of the volumes up to
`read_up_to` only, then passed through a guard. Nothing of a volume past the boundary enters it,
the manifest included: no text, name, alias, kind, file name, count or date. A `rename` or a
`same` of an unread volume is not applied; a fact learnt later is not there. Voices, `main` and
`characters.json` are never shown.

**The guard.** An extract or a summary of a volume read may have been written by an agent that
knew more. The names that the volumes past the boundary write, and the names of
`characters.json`, are stopped unless the reference text of a chapter read holds them. A line
that holds a stopped name is held out of the view, an entity whose name is stopped has no note,
and a borrowed summary that holds one is left out whole; nothing in the view marks the absence.
The command gives numbers only (`2 lines held, 1 summaries left out`); the details (the merged
copy, the line, the rank of the word) go to `build/private/vault/held.json`. A held line is
shown to no one to be "accepted": it may be the leak itself. It is corrected in its extract
against the chapter's text, or it passes by itself once the boundary reaches the volume that
gives the name.

**The output** speaks of the visible part only:

```
view: vault
through vol02: 41 notes
12 files written, 0 removed
2 lines held, 1 summaries left out
```

Without a boundary, the second line is `no boundary: everything merged is shown, <n> notes`;
at `read_up_to = "vol00"`, `nothing is readable yet: read_up_to is vol00`, and the view holds
its index only. `<n> edited files saved under build/private/vault/edited` comes when a
generated file was edited, and `the vault is merged through <vol> only` when a volume read waits
for its merge: the view then stops at the last volume merged.

**The boundary moves forward**: run the command again; new notes, new facts in old notes,
renames and identities revealed are applied. **It moves back** (a typing error corrected): the
same command removes what goes past it, and says how many files, never which. It knows its files
by the manifest, or, when the manifest is missing or damaged (an entry that points outside
`vault/` damages it, and nothing outside the view is then read nor removed), by the
`generated: fullcast` mark of their header.

**The view does not shrink** while a volume read waits for its merge (newly annotated, to merge
again, or with all its chapters gone from the annotation and its copies still there): when the
merged part became shorter than that of the view in place, and the boundary did not move back,
nothing is written, and the command says `view kept as it is: <n> read volumes wait for their
merge`, then the path of each. Once they are merged, the view is written again, shorter if a
volume left the work.

**The owner's files.** Only generated files are rewritten or removed; `.obsidian/` and the
owner's own notes are never touched. A generated file the owner edited is copied under a neutral
name to `build/private/vault/edited/` before it is rewritten or removed. If a file of the owner
has the path of a note to write, the command stops with that path and writes nothing: rename
it, then run the command again.

**Its checks**, in `fullcast vault check` and `fullcast vault status`, computed as the command
would write the view, never naming a note: `view_stale` (warning, on `vault`): the boundary or
the merged copies read changed since the view, or a generated file differs from what the command
would write; `view_ahead` (error, on `vault`, with a number): the view was written for a higher
boundary, or holds generated files that should no longer exist (their number, never their
name); `view_held` (warning, on `vault-store/<vol>`, with the number of lines held of that
volume read). A view in place that still shows a line the guard now holds (written before a
merge brought the name) gives `view_stale` and `view_held`, without the line; the next
`vault view` writes it again without it. `store_opened` (error): a `.obsidian/` folder in
`vault-store/` or at the root of the work; Obsidian must open `vault/` only. Its limit: an
Obsidian opened above the work, or on `annotations/`, is not seen.

**Without a manifest**, an edit of the owner cannot be told apart: every marked file whose
content differs from the note to write, or that is about to be removed, is first copied to
`build/private/vault/edited/`.

**A limit of Obsidian.** Obsidian keeps, in its own settings under `.obsidian/`, the names of
the notes opened recently. A note removed when the boundary moved back may still be named there.

**The owner's way through it** (the `keep-vault` skill leads it):

1. **Open the view.** Open `vault/` as a vault in Obsidian, and nothing above it nor
   `vault-store/`. Start from `Index.md`. Notes of your own may live in `vault/` beside the
   generated ones: the view never touches them.
2. **Say that a volume is read.** Tell the skill; it changes `read_up_to` in `project.toml`
   and runs `fullcast vault view`. The view grows to the new boundary. Before a first view
   without a boundary, the skill asks you: it would show everything merged.
3. **Have a line corrected.** Point at the line in a note; it carries its date (`vol03 ch07`).
   The skill corrects it in the extract of that chapter, against the chapter's text, merges the
   volume, then runs `fullcast vault view` once the merge has succeeded. A held line is
   never shown to you: when `fullcast vault status` lists a volume under `held out of the view:`,
   the skill launches that volume's `fullcast:vault-keeper` with `<vol> held`, which reads each
   entry of `build/private/vault/held.json` (`copy`, `extract`, `line` in the copy, `word`, the
   rank of the word, never the word), corrects or removes the line in the working extract with
   the words of its chapter, merges, and runs `fullcast vault view`. It follows the rules of a
   volume past the boundary even for a volume read: numbers and paths only.

## The note of an entity

```
fullcast vault show <name-or-handle> [--as-of <vol> [<CC>]] --project <folder>
```

It writes the note of one entity, as the vault knows it at a point, to a private file, and
prints only its path and the last volume it read:

```
show: build/private/vault/show/3fa29c01-vol02.md
merged through: vol02
```

**The point.** Without `--as-of`, the end of the volume `read_up_to`; without a boundary,
everything merged. `--as-of vol03` is the end of that volume; `--as-of vol03 07` is the point
just before that chapter, the same as the context pack of that chapter. The note is that of a
vault that never read anything past the point: no extract after it enters. `merged through`
gives the last volume read (`none` when nothing was): a volume that is not merged yet stops the
reading before it, and the line says so.

**The entity.** A name is looked for as a name of the moment, then as a former name, then as
an alias known at the point: an alias borne by one entity at the point finds it; an alias that
several entities bear is refused; an alias the story gives only after the point finds nothing.

**The file.** `build/private/vault/show/<handle>-<vol>[-<CC>].md`, or `<handle>-all.md` without
a boundary nor `--as-of`: no file name comes from the work. Given a handle, the file bears that
handle as typed (in lower case), even when a `same` joined its entity to another one. The screen never shows a word of
the note, whatever the point.

**The note.** The title is the entity's name at the point; then its type, its kind and its
handle; its aliases, each with its date; then four fixed sections:

- `## Identity`: the `identity`, `age`, `status` and `place` facts;
- `## Relations`: one sub-section per other entity, with the `relation`, `address` and `with`
  lines of the pair; a form of address that differs from the one before is marked
  `(changed)`; a line written on the other entity's side appears too, after `From:`;
- `## Speech`: the `speech` facts;
- `## Facts by volume`: every other fact (`fact`, `time`), one sub-section per volume.

Each line starts with its date (`**vol03 ch07**`); a deduced fact keeps `(deduced)`; a link
leads to the entity's name at the point and shows the name as written. Voices are never shown.
The note is not passed through the view's guard: an earlier fact that uses a name the story
gives later is written as it is.

**Refusals**, exit code 1, with fixed texts that never repeat the argument:

| Case | Text |
|---|---|
| nothing has that name or handle at the point, whether it exists later or not | `nothing by that name or handle at this point` |
| a point past `read_up_to` with a name: a handle (eight hexadecimal characters or more) is needed, so that no word of the story is on a command line | `past read_up_to, name the entity by its handle` |
| a name that is no name at the point but an alias several entities bear | `several entities go by that name: use a handle` |
| `read_up_to = "vol00"` without `--as-of` | `nothing is readable yet: read_up_to is vol00` |
| a list of chapters or an annotation up to the point does not read | `an input file does not read: run fullcast vault check` |

The command opens no volume after its point.

## The context pack

```
fullcast vault context <vol> <CC> [--for annotator|reviewer] --project <folder>
```

It answers one question for the agent that annotates or reviews a chapter: what did the vault
know, just before this chapter, of what the chapter names? It writes a private file,
`build/private/vault/context/<vol>-<CC>.md` (`<vol>-<CC>-reviewer.md` with `--for reviewer`),
and prints only its path and numbers:

```
context: build/private/vault/context/vol03-07.md
entities: 4 characters, 1 places, 2 terms; left out: 0; size: 6120; merged through: vol02
```

`merged through` is the last volume read (`none` when nothing was). Without a vault it prints
the single line `no vault in this project`, writes nothing and exits with code 0: an agent may
always call it, and reads a file only when a path is printed.

**Before this chapter.** The merged copies of the earlier volumes, and those of the earlier
chapters of the same volume when it is already merged; never the chapter itself, never what
follows. On the first pass of a volume its chapters are not merged yet: the pack reflects the
end of the volume before. A volume that waits for its merge stops the reading before it, and
the pack says so. The pack comes in addition to the summaries and annotations of the earlier
chapters, which the agents read anyway; it does not replace them.

**The entities.** Those known at that point whose name of the moment or a known alias is in the
chapter (its text, its summary), or that carried one of its voices in an earlier chapter, by
class: speakers, characters named, characters known by an alias they alone bear, places, terms,
then entities known by an alias several bear (marked `ambiguous`). The pack fills in that order
up to its budget, `max_chars` (`reviewer_max_chars` with `--for reviewer`); a pair of characters
counts when its second member enters, and an entity whose entry, pairs included, would go over
the budget is left out. A tenth of the budget is kept for `Recently`.

**The content**, under fixed titles; each entity with its type, its kind and its handle, each
line with its date:

- `## Sources`: how far the vault is merged, in numbers; the volume and chapter of each merged
  copy that does not read and is left out;
- `## Who is here`: per character, the name of the moment, the known aliases, the last `age`,
  the last `place`, the `status_lines` latest `status`, the first `identity` line and the
  `identity_lines` latest, the `speech_lines` latest `speech`;
- `## Pairs`: only the pairs of characters kept that have an `address` or `relation` fact
  between them; each way, the form of address of the moment, since when, and the one before;
  the `relation_lines` latest relations;
- `## Places`, `## Terms`: the first `identity` line and the last fact;
- `## Recently`: the `recent_lines` latest time markers and event lines;
- `## Not included`: one line per entity left out, with name, type, kind and handle; beyond
  `not_included_max`, a count.

`--for reviewer` doubles the line counts of each entity and adds its `reviewer_fact_lines`
latest `fact` lines. Voices and `main` never appear. Nothing depends on the day: two runs give
the same bytes. The pack is not passed through the view's guard: an earlier fact that uses a
name the story gives later is written as it is.

**Refusals**, exit code 1, on the error output:

| Case | Text |
|---|---|
| the chapter has neither a text nor an annotation in that volume | `no such chapter in this volume` |
| a list of chapters or an annotation up to the chapter does not read | `an input file does not read: run fullcast vault check` |

The command opens no volume after its chapter.

## Case table

Each line is tested. A code is printed as `<path>:<line>: <severity> <code>`, without a word of
the extract.

| Line | Accepted or code |
|---|---|
| two sections with one title (after Unicode normalisation), or two `## @chapter` | `duplicate_section` |
| a paragraph, a `###` title, a nested list, text before the first section or outside the lines above | `bad_line` |
| `aliases:` or `voice:` after a fact, or repeated | `bad_line` |
| `voice:` in a section that is not a `character` | `bad_line` |
| a link or a target `[[Name#…]]` | `bad_line` |
| an unknown facet, or one the type does not allow | `bad_facet` |
| no target for `relation`, `address` or `with`; a target equal to the section; `address` to a section that is not a `character` | `bad_target` |
| an empty text, except for `with` | `bad_line` |
| a `with` fact with or without text | accepted |
| an empty name, or one holding `\|`, `[[` or `]]`, or starting with `@`, in a title, an alias or a link | `bad_name` |
| an unknown type or kind; a kind on a `place` or an `event`; no type | `bad_type` |
| `unnamed:` anywhere but right after `## @chapter`, or repeated | `bad_line` |
| `quote:` after anything but a fact, an `aliases:` line or an identity line, or twice | `bad_line` |
| an empty `quote:` | `bad_quote` |
| an `@identity` line that is neither `rename` nor `same` | `bad_line` |
| a header that does not match the path, an unknown, repeated or missing key, a wrong value, no header | `bad_header` |
| a file with a byte order mark, Windows line ends | accepted |
| an extract reduced to its header; a section without facts | accepted |
| a text holding colons (only the first `: ` separates) | accepted |
| a target or a link that is not a title of the same extract | `unknown_link` |
| the left-hand name of `rename` or `same` without a section | accepted |
| the right-hand name of `rename` or `same` without a section, or equal to the left-hand name | `bad_identity` |
| a `rename` whose left-hand name is not known before the chapter, whose entity is of another type than the right-hand section, or whose right-hand name another entity bears or bore | `bad_identity` |
| a `same` with a member unknown before the chapter (born in it), of two types, or of one entity | `bad_identity` |
| the left-hand name of a `rename`, or either member of a `same`, not known, in an extract checked alone, without the other chapters of its volume | accepted |
| a `rename` that gives an entity back one of its own former names | accepted |
| the left-hand name of a `same` among the aliases of the right-hand section of the same extract | accepted |
| a section whose type, or explicit kind, differs from its entity's | `type_conflict` |
| a section without a kind, for an entity that has one | accepted |
| two titles of one extract that designate one entity (its name and a former name) | `duplicate_section` |
| a title that is a former name of its entity | `former_name` |
| a title that makes a new entity and differs from a known name or another title only by case, accents, a leading article or elision; a title equal to a known alias | `possible_duplicate` |
| a title that differs from a known name by a first word that is not an article | accepted |
| an alias equal to the name, of the moment or former, of another entity | `alias_is_name` |
| an alias equal to a former name of its own entity | accepted |
| an alias another entity carries too | `shared_alias` |
| a voice carried by another entity than in an earlier chapter | `voice_two_entities` |
| a renamed character that speaks, without repeating `voice:` | accepted |
| a form of address of a pair, in one way, other than the one before | `address_change` |
| a `quote:` of fewer than four words, or whose words do not follow each other in any part of the reference text (a quote across two parts included) | `bad_quote` |
| a `quote:` copied with other quote marks, spaces or apostrophes than the text; a `quote:` from a comparison text or a sentence corrected in review | accepted |
| a new title, a new alias or the right-hand name of a `rename` absent from the reference text, whose words are a name or an alias of `characters.json` | `name_from_cast` |
| a new name of a `character`, a `place` or a `term` absent from the reference text, not in `characters.json` | `name_not_in_text` |
| a new name of an `event` absent from the reference text, not in `characters.json` | `name_not_in_text` (warning) |
| a new name found in the text whatever its case, a final precision in brackets set aside; found only in the reviewed text or a comparison text | accepted |
| a new name found only in the text or a comparison text of another chapter, or cut between two parts of the reference text | `name_not_in_text` |
| a name introduced by an earlier chapter, absent from this chapter's text | accepted |
| a title in the text that `characters.json` lists as an alias of another name | accepted |
| a name with an elided article where the text does not have that article | `name_not_in_text` |
| `name_from_cast` or `name_not_in_text` in an extract checked alone, without the other chapters of its volume | warning |
| a voice of the annotation carried by a `voice:` line, by a title like it, by the entity that carried it last, or declared `unnamed:` | accepted |
| a voice of the annotation, other than `narrator`, that no section carries and `unnamed:` does not declare | `voice_without_note` |
| a voice in two `voice:` lines, or in `voice:` and `unnamed:` | `voice_twice` |
| a voice in `voice:` or `unnamed:` that is not a voice of the chapter's annotation | `voice_unknown` |
| `narrator` in `voice:` or `unnamed:` (never a voice to carry) | `voice_unknown` |
| a section for each member of a `same` of the same extract | `duplicate_section` |
| in a volume already merged, a line added or changed since its merged copy, without `quote:` | `missing_quote` |
| a kept and annotated chapter without a working extract | `missing_extract` |
| an earlier annotated volume not merged (merge); without a count, an earlier volume changed during the merge | `out_of_order` |
| the same, for `check <vol> <CC>` | `out_of_order` (warning) |
| a working extract of a chapter not kept or not annotated | `unexpected_extract` |
| a merged copy that does not read as an extract | `needs_merge` (error) |
| a list of chapters or an annotation that does not read | `bad_line`, line 0 |
| a line of `recheck.tsv` that is not a volume, a chapter and a volume | `bad_line` |
| a volume read with pending extracts; to merge again; with requests to re-check | `pending`, `needs_merge`, `recheck` (information) |
| a volume past the boundary that needs upkeep, whatever the reason | `upkeep` (information, no count) |
| a `.obsidian/` folder in `vault-store/` or at the root of the work | `store_opened` |
| a view written for a higher boundary, or holding generated files that should no longer exist | `view_ahead` (error, their number) |
| the boundary or the merged copies read changed since the view; a generated file that differs from what the command would write | `view_stale` (warning) |
| lines of a volume read that the guard holds | `view_held` (warning, their number) |
