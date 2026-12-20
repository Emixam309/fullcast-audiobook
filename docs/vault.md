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
mentions of the other) keeps its own chapter and line, earlier than the `same`. A kind is not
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
