# File formats: chapter texts, annotations, assembled chapters and requests

This page is complete on its own: an annotator who reads it can turn a draft into valid
decisions. Every example is invented.

Files of one volume (`vol03`, chapter `07`):

| File | Written by | What it holds |
|---|---|---|
| `text/vol03/chapters.toml` | `fullcast import`, then you | every section of the book, kept or not, and why |
| `text/vol03/07.txt` | `fullcast import` | the chapter text |
| `build/annotate/vol03/07_draft.tsv` | `fullcast annotate draft` | the chapter cut into numbered segments: what the annotator reads |
| `annotations/vol03/07_decisions.tsv` | the annotator | who speaks each segment and how |
| `annotations/vol03/07.json` | `fullcast annotate apply` (never by hand) | the final annotation |
| `annotations/vol03/07_review.tsv` | reviewers | proposed changes, accepted or not |
| `annotations/vol03/07_summary.md`, `annotations/vol03/volume_summary.md` | the plugin's agents (no command) | a summary of the chapter, of the volume |
| `annotations/vol03/07_review_notes.md`, `annotations/vol03/volume_review.md` | the plugin's agents (no command) | the reviewers' notes on the chapter, on the volume |
| `source/vol03/07_<lang>.txt` or `source/vol03/<lang>.txt` | you, optional | a comparison text: the original or another translation (plain UTF-8), per chapter or for the volume, read by the reviewing agents; the EPUB files of `source/` are the books imported |
| `characters.json`, `cast.json`, `nuances.tsv` | you | who speaks, which recordings carry each voice: see [casting](casting.md) |
| `lexicon.tsv` | you | respellings for the voice, applied just before synthesis: see [checks](checks.md) |
| the word list of `fullcast lexicon census --words` | you, optional, any place | the words of the book's language, one per line (UTF-8), case ignored; none ships with the tool |
| `src/fullcast/languages/<code>_respellings.tsv` | the tool's repository, a line only once the owner chose it by ear | respellings of common dictionary words of a language, in the format of `lexicon.tsv`, applied right after the project's `lexicon.tsv` and before the language rules; never a name or a term of a work. A faulty line is reported like one of `lexicon.tsv`, with its number. A new line changes the text sent, so the takes, only of the lines holding a word it matches. French has a table with no line yet |
| `src/fullcast/languages/<source>_to_<target>.tsv` | the tool's repository | rules that respell words of one language for a voice reading another: `<regular expression><TAB><replacement>[<TAB><note>]`, applied once, left to right (not in file order over the whole text); read only by `fullcast lexicon respell`, which prints `lexicon.tsv` lines |
| `checks_accepted.tsv` | you | warnings of `fullcast check` you have settled: see [checks](checks.md) |
| `build/chapters/vol03/07.wav`, `07.timeline.json` | `fullcast assemble` | the chapter, and where each take is in it (section 9) |
| `build/relisten/vol03/07/` | `fullcast assemble` | short extracts to hear again (section 10) |
| `build/audit/vol03.json` | `fullcast audit` | words said wrong across the volume (section 11) |
| `build/lexicon/census/vol03.tsv` (`vol03_vol05.tsv` for several volumes); under `build/private/lexicon/census/` when one is past `read_up_to` | `fullcast lexicon census` | the foreign words nothing respells yet: `word`, `count`, `chapters`, `example`, tab-separated, with a header; overwritten by the next run (see [checks](checks.md)) |
| `covers/vol03.jpg` (or `.jpeg`, `.png`) | you, optional | the volume's cover, put in its m4b (section 12) |
| `build/m4b/vol03.m4b` | `fullcast produce` | the volume as one audiobook (section 12) |
| `build/produce/vol03.json`, `vol03.plan.json` | `fullcast produce` | what each step last read and wrote, to resume: see [produce](produce.md) |
| `review/requests/<id>/` | `fullcast request new`, then the review page | what the AI asks the owner to hear or decide, and the answer (section 13) |
| `review/remarks.jsonl`, `review/remarks_done.json` | the review page, `fullcast remarks at --note` or `fullcast remarks bookmarks`, then `fullcast remarks done` | remarks left on takes and voices (section 14) |
| `build/jobs/<job id>.log` | a command started from the local page | its output (section 16) |
| `proposals.md` | the plugin's `listening-feedback` skill (no command), optional | rules heard while listening that hold for a whole language or for the engine: proposed changes of the fullcast repository, never applied to the installed tool |
| `vault-store/vault.toml`, `handles.key`, `recheck.tsv` | `fullcast vault init`, then the plugin's agents | the vault's settings, the salt of its handles, the extracts to check again: see [vault](vault.md) |
| `vault-store/vol03/07.md` | the plugin's agents | the chapter extract: what the chapter establishes, dated: see [vault](vault.md) |
| `vault-store/vol03/merged/07.md`, `merged.json` | the vault's merge (never by hand) | the merged copy the readers read, and the state of the merge: see [vault](vault.md) |
| `vault/` | the vault's reading view (never by hand) | the view the owner opens in Obsidian, up to `read_up_to`: see [vault](vault.md) |
| `music/music.toml` | `fullcast music init`, then you | where your tracks are, which titles may show, the levels and placing of the music: see [music](music.md) |
| `music/library.json` | `fullcast music add` | the catalogue of your tracks, known by their content: see [music](music.md) |
| `music/sheets/<track>.json` | you, or the plugin's agent on your word, or by itself if you chose so (no command), checked by `fullcast music check` | what a track is and what it is for: mood, energy, vocals, whose theme, what it is kept for: see [music](music.md) |
| `music/plans/vol03/07.json` | the plugin's agent (no command), checked by `fullcast music check` | the music of a chapter: which track starts where, how it ends, and why: see [music](music.md) |
| `music/analysis/<track>.json` | `fullcast music analyze` | the form of a track: beats, sections, silences, articulations, repeats, key moment, and where its bars came from: see [music](music.md) |
| `music/transitions.json` | `fullcast music propose` and the other music commands (never by hand) | every transition proposed, kept or refused, with its points in samples, its fade and the proof of the sound heard: see [music](music.md) |
| `music/bookends.toml` | you | the opening, the quote and the ending of each volume: their tracks, lines and chapter numbers; `fullcast music bookends` writes their chapters from it: see [music](music.md) |
| `music/plans/vol03/bookends.json` | `fullcast music bookends` (generated, never by hand) | the bookends plan of a volume: the track and the passages without singing of its opening and ending, and the early start of the ending; the source of their mixes: see [music](music.md) |
| `music/plans/vol03/bookends.written.json` | `fullcast music bookends` (generated, never by hand) | the digests of the bookend chapters it wrote, by chapter number: how it knows a file you retouched; not a plan: see [music](music.md) |
| `music/pins.json` | `fullcast music pin` | your own choices of a track for a scene: the plan must lay that track on that segment: see [music](music.md) |
| `build/chapters/vol03/07.mix.flac`, `07.mix.json` | `fullcast music render`, or the music step of `fullcast produce` | a chapter with its music, and what it was made from: see [music](music.md) |
| `build/music/sources/<source>/<media_item>.cues.json` | `fullcast music recognize` | the tracks heard in a media item, and when: numbers and track ids only: see [music](music.md) |
| `build/music/vocals/<track>.json` | `fullcast music analyze --vocals` | a proposal: whether a track is sung, its passages without singing, and how many words a sung one has: see [music](music.md) |
| `build/music/hints/<track>.json` | `fullcast music analyze` | leads to check by ear: how strong a track is, whether it is probably sung, which instruments it has, which tracks may have its melody (first minutes alike, or a passage in common); numbers, track ids and AudioSet class names only: see [music](music.md) |
| `build/music/moods.json` | `fullcast music analyze` | the mood of tracks in time, learned from the scenes of a video source that volumes read hold: weights by group of emotions and track ids only: see [music](music.md) |
| `build/music/melody/<track>.npy`, `.json` | `fullcast music analyze --variants` | the melody of a track (its chroma), and the decoding it was read from: see [music](music.md) |
| `build/music/prints/<track>.json`, `.npy` | `fullcast music analyze --instruments` | the instruments heard in a track and its prints (the AudioSet model), from which close tracks are computed: see [music](music.md) |
| `music/usage/<track>.json` | the plugin's `cue-describer` agent (no command) | the uses of a track seen in a video source, each tied to the volume of its media item, with what the agent says of the scene; never shown: see [music](music.md) |
| `build/private/music/sources/<source>/<media_item>.md` | `fullcast music recognize` | the context of each use of a media item, with the subtitle lines around it, for the `cue-describer` agent: see [music](music.md) |
| `music/scenes.json` | `fullcast music brief` | the uses of a video source linked to segments of the book, with proposed anchors: proposals, never shown: see [music](music.md) |
| `media/media.toml` | you | the sources (dubbed media items, audiobooks) to find voices in, and the media settings: see [media](media.md) |
| `build/media/sources/<source>/<code>/probe.json` | `fullcast media add`, `fullcast media tracks` | the tracks of a media item's file: numbers, codecs and language codes; their titles and the language labels that are no code are in `build/private/media/sources/<source>/<code>/track_titles.json` and `track_languages.json`: see [media](media.md) |
| `build/private/media/sources/<source>/files.json` | `fullcast media add` | which file is each media item of a source: see [media](media.md) |
| `build/media/sources/<source>/access.json` | `fullcast media add` | how the engine reads a source's folder: through a mount or through a copy, and why; no path, no file name: see [media](media.md) |
| `build/private/media/sources/<source>/<code>/cues.json` | the media commands | the lines of each subtitle track of a media item, with their times and speakers: see [media](media.md) |
| `build/media/sources/<source>/<code>/state.json` | `fullcast media prepare` | where each step of a media item's preparation stands: the digest of its inputs, its slices, its state, a code when it failed: see [media](media.md) |
| `build/media/sources/<source>/<code>/mix.flac` | `fullcast media prepare` | the dubbed track as extracted; deleted once separated, unless `keep_mix`: see [media](media.md) |
| `build/media/sources/<source>/<code>/voice.flac` | `fullcast media prepare` | the voice of a media item, one channel: see [media](media.md) |
| `build/media/sources/<source>/<code>/rest.flac` | `fullcast media prepare` | everything but the voice (music and effects), two channels, at 44,100 Hz: see [media](media.md) |
| `build/media/sources/<source>/<code>/levels.json` | `fullcast media prepare` | the level of `voice.flac`, frame by frame: see [media](media.md) |
| `build/private/media/sources/<source>/<code>/words.json` | `fullcast media prepare` | the words heard on `voice.flac`, with their times and probabilities: see [media](media.md) |
| `build/private/media/sources/<source>/<code>/units.json` | `fullcast scout clips` | the sentences heard on `voice.flac` of a source without speaker names (`{"format": 1, "units": [{"id", "start", "end", "text"}]}`), written once: see [media](media.md) |
| `build/media/sources/<source>/<code>/clips.tsv` | `fullcast scout clips` | one line per clip of a media item, numbers and flags only; the clips are `clips/<hundredths>.wav` beside it: see [media](media.md) |
| `build/private/media/sources/<source>/<code>/texts.tsv` | `fullcast scout clips` | the text, the words heard and the subtitle of each clip: see [media](media.md) |
| `build/media/sources/<source>/<code>/spectrum.json` | `fullcast scout recordings` | per part of a media item, its speech spectrum by bands and its noise floor, numbers only, with the digest of the voice track measured: see [media](media.md) |
| `build/media/sources/<source>/recordings.json` | `fullcast scout recordings` | which parts of a source share a recording: per recording (`r1` the main one) its seconds, floor and distance, per part its media item, times and recording; numbers and ids only: see [media](media.md) |
| `build/media/dubs/<dub>/rows/<id>/row.tsv` | `fullcast scout clips` | each clip of a line of the speakers table against the centre of its voice: distance, worst window, register: see [media](media.md) |
| `build/media/dubs/<dub>/groups.json` | `fullcast scout groups` | the groups of the voices nobody is named for (`{"format": 1, "groups": [{"id", "centre", "clips", "media_items", "seconds", "representatives"}]}`); their clips to listen to in `groups/<group>/` beside it: see [media](media.md) |
| `media/groups/<dub>.json` | `fullcast scout groups`, `fullcast scout speakers --set` | the centre of each group whose line carries a decision (`{"format": 1, "centres": {"group-NNNN": [...]}}`), numbers only; a group heard only in media items not read yet keeps it in `media-store/groups/<dub>.json`: see [media](media.md) |
| `media/speakers.tsv` | the media commands, the agent, you | which subtitle speaker is which voice of the book; a hidden line keeps only its id: see [media](media.md) |
| `media/proposals/<voice>.json` | the agent, you, `fullcast scout table` | which clips each reference of a voice is made of, for the common part (`<voice>.<vol>.json`: for a volume); a hidden one waits in `media-store/proposals/prop-NNNN.json`: see [media](media.md) |
| `voices/<voice>/lora/dataset/` | `fullcast scout dataset` | the training set of a voice: `train.jsonl`, `val.jsonl` (`audio`, `text`, `duration`) and `dataset.json`; `voices/<voice>/volNN/lora/dataset/` for a volume: see [media](media.md) |
| `voices/<voice>/lora/<run>/run.json` | `fullcast cast train` | a LoRA training run (`run-NNN`, next to its `dataset/`): `format`, `voice`, `volume`, `dataset` (the set's digest), `base_revision`, `settings` (the training settings that make the run), `done_steps`, `points` (`step`, `folder`, `validation_loss`), `state` (`running`, `paused`, `done`, `failed`, `stale`): see [casting](casting.md) |
| `voices/<voice>/lora/<run>/launches.json` | the engine's worker | each launch of the run's training: `from` (the step it starts from), `source` (`start`, `latest`, `step`: state rebuilt from a kept point, `restart`: back to step 0), `stopped_at`; and `base_revision`. `fullcast cast train` counts the resumes from it |
| `voices/<voice>/lora/<run>/compare-<vol>.json` | `fullcast cast compare-lora` | a comparison of the run's points with the base model on lines of a volume: `format`, `voice`, `volume`, `run`, `resumes`, `rebuilt`, `restarts`, `lines` (the segment ids of each line), `seeds`, `takes_dir` (the comparison's takes, under `build/lora-compare/`), `variants` (`label`, `folder`, `digest` as the engine computes it, `means`, the measures of each line and seed), `failed_lines`, `noise`, `deltas`, `verdicts` (`gain`, `within_noise`, `worse` per point and measure), `request` (the listening request's id, null past `read_up_to`): see [casting](casting.md) |
| `media-store/` | the media commands | the hidden store: what was decided on hidden media items, not to be opened: see [media](media.md) |

**The spoiler boundary.** `read_up_to` in `project.toml` names the last volume the owner has
read; past it, everything shown holds numbers and paths only and the details go to
`build/private/`. Ask the owner how far they have read; never assume it. If they have read
none of the book, write `read_up_to = "vol00"`: every volume is then past the boundary. Leave
the line out only if they have read every volume, including those to come: without it,
nothing is hidden.

## 1. Chapter text (`text/<vol>/CC.txt`)

UTF-8, one paragraph per line, one blank line between paragraphs, one final newline. No tab,
no space at either end of a line. A scene break is a line `***`. The first paragraph is the
chapter heading, read aloud like the rest.

The text is the book as written. Import only removes what is never read: ruby readings (their
base text stays), footnote markers and notes, images, soft hyphens and zero-width spaces; it
turns no-break and other special spaces into plain spaces and decoration lines into `***`.
Respellings for the voice come later (lexicon, language rules), never in this file.

You may correct a chapter text by hand before annotating it. Once a chapter is annotated, a
text change goes through a review row instead (section 6), so that the change is recorded.

## 2. Sections (`text/<vol>/chapters.toml`)

```toml
source = "source/book03.epub"
book_title = "The Glass Orchard"
book_author = "A. Writer"
book_language = "en"

[[section]]
number = "04"
title = "Chapter One: Frost"
kept = true
reason = "chapter"
file = "04.txt"
characters = 18234
```

Every section of the book is listed in reading order. `kept = false` sections are neither
annotated nor read: every step (`check`, `plan`, `generate`, `audit`, `assemble`,
`relisten`, `m4b`, `produce`) reads the kept sections only. A chapter annotated and then set
to `kept = false` is left out of the next plan and the next m4b; `fullcast check` warns
about it (`not_kept`). Its takes and its assembled chapter stay in `build/`, unused, until
you remove them. Reasons: `chapter` (a chapter in the table of contents), `skipped_title`
(front or back matter, from its title), `no_text`, `not_in_toc` (before the first entry of
the table of contents: cover, title page), `toc_page`, `not_linear` (outside the reading
order). Every entry of the table of contents is listed: as the section it starts, or with the reason
it starts none: `same_place_as` (the next entry starts at the same place and holds the text),
`anchor_not_found` (its text stayed in the section before), `file_not_in_spine`, and
`not_linear` / `toc_page` for an entry inside a file read whole. `fullcast import` prints
the same list as a table, every time (`section | kept | reason | title`; past `read_up_to`
without the titles). Edit `kept` freely. `fullcast import` never overwrites this file or a chapter text
that differs from what it would write, unless you pass `--force`; an identical re-import
writes nothing. With `--force`, the chapter texts of the earlier import that the new one
does not write are moved to `build/previous-import/<vol>/` (never deleted; the command says
how many and where).

## 3. The draft (`build/annotate/<vol>/CC_draft.tsv`)

`fullcast annotate draft vol03 07` cuts the chapter into segments and writes:

```
# fullcast draft vol03/07, language en, 9 segments
# Copy the next line, as is, at the top of the decisions file.
draft	e4946fc7090e
# id	kind	text  (kinds: narr, tag = dialogue tag, quote, silent = nothing to say, break = scene break)
0001	narr	Chapter One: Frost

0002	narr	The orchard was white when Pell came back.

0003	quote	"You're late,"
0004	tag	said Ilse.
0005	quote	"The gate froze again."

0006	narr	Pell shrugged. Typical, he muttered, and hung his coat by a book called
0007	quote	"Frost".

0008	break	***

0009	narr	By noon the frost had gone.
```

One line per segment: `id`, a tab, the kind, a tab, the text. A blank line separates
paragraphs. Kinds:

- `narr`: narration.
- `quote`: words between quotation marks (« », “ ”, " ", 「 」, 『 』 and the marks of the
  language), or a paragraph that opens with a dialogue dash. A quote that runs over several
  paragraphs gives one quote segment per paragraph.
- `tag`: a short dialogue tag right after a quote or inside one (`said Ilse.`). It is
  narration; the mark only says that the tool recognised it.
- `silent`: a quote with nothing to say (`« … »`, `"..."`). It takes no decision and is not
  read; `tag <id> quote` it if it must be voiced.
- `break`: a scene break. It takes no decision.

The draft only cuts at punctuation. It never guesses who speaks, and it can be wrong: above,
the quoted title `"Frost"` is cut as a quote, and Pell's word *Typical*, spoken without
quotation marks, stays inside the narration of `0006`. You fix the cutting with three
operations (section 4.4).

Ids are four digits (more for very long chapters). A segment's id never changes meaning:
corrections, retakes and reports refer to it. The `draft` line identifies the cutting: if the
chapter text, the cutting rules or the project's language change, the digest changes and
decisions written for the old draft are refused.

Segments are exact slices of the text: joined, they give the chapter back, to the character.
Spaces at a cut belong to the segment before it. The listing shows each text without the
spaces at its ends.

## 4. Decisions (`annotations/<vol>/CC_decisions.tsv`)

Plain text, one line per decision, fields separated by **tabs** (not spaces). Blank lines and
lines starting with `#` are ignored. The `draft` line copied from the listing must appear
exactly once; put it at the top (the tool accepts it anywhere).

### 4.1 Decision lines

```
id  voice  family  nuance  intensity  flag  flag ...
```

- `id`: a segment id from the listing (or one made by an operation, section 4.4).
- `voice`: `narrator`, or the name of a character exactly as in `characters.json`.
- `family`: one of `calm`, `joy`, `tenderness`, `sadness`, `worry`, `fear`, `anger`,
  `surprise`, `solemn`, `tension`.
- `nuance`: short free text (`dry teasing`, `forced cheer`). May be empty.
- `intensity`: `1` (light), `2`, `3` (strong). Empty means `1`. It is recorded for the
  review only: no step of generation reads it, and a `3` is not read stronger than a `1`
  (the family, the nuance and the register flags are what change the reading).
- flags: zero or more, one per field (section 4.3).

Trailing empty fields may be left out: `0005	Ilse` is a complete line. A field in the middle
that you leave empty still needs its tab: `0003	Ilse	anger		2` (no nuance, intensity 2).
A full line with flags: `0012	Ilse	fear	sudden alarm	3	shout	uncertain`. Values may hold
spaces (`ref=pensive reading`, `pov=Old Marta`); fields are split on tabs only.

### 4.2 What needs a line

**Narration runs.** A decision on a `narr` or `tag` segment is a *narration line*: it sets
the voice and emotion of all narration from that segment on, until the next narration line.
Write one at the first segment of the chapter, then one wherever the reading of the narration
should change (a new scene, a change of mood, a passage told by another character). Narration
segments without a line follow the last narration line; dialogue tags too.

**Scenes start from nothing.** After a `***` break, the narration needs its own narration line
(the first narration segment after `***` without one is `missing_decision`), and the repeat
rule for quotes starts again (see Quotes). A `scene` flag on a line also restarts the repeat
rule.

**Who narrates.** The book's main narrator is always the voice `narrator`, whether the story
is told in the first or the third person, and also when a heading with their name announces
that the story comes back to them. `pov=<name>` is only for a passage told by **someone
else**: a narration line with that character as voice and `pov=<name>`; inside that passage,
further narration lines with the same voice keep the pov without repeating it. When the
passage ends, write a narration line back to `narrator`. Headings are read by `narrator`.
Example: the narrator is Pell; a chapter section headed `Ilse` is told by Ilse, then a section
headed `Pell` returns to him:

```
0040	narrator	calm	heading
0041	Ilse	worry	restless night			pov=Ilse
0055	Ilse	fear	the storm
0070	narrator	calm	heading
0071	narrator	calm	back home
```

(`0040` and `0070` are the headings; `0055` keeps `pov=Ilse`; from `0071` on, Pell narrates
again, as `narrator`, never `pov=Pell`.) Any other character voice on narration is refused
(`narration_voice`): words spoken without quotation marks are made a quote first
(`tag <id> quote`).

**Check the tags.** A `tag` segment is read by the narrator. If the draft marked spoken words
as a tag, `merge` it back into its quote or `tag <id> quote` it.

**Quotes.** Every `quote` segment needs its own line, and the voice is always required on it.
A quote interrupted by a tag (`"You're late," said Ilse. "The gate froze."`) is two quote
segments: each piece needs its own line. If you leave the family empty, the quote repeats the
family, nuance and intensity of the previous quote of the same voice **in the same scene**; the
first quote of each voice in a scene must give a family. Imagined or hypothetical words in
quotation marks (what someone might say, a rumour) are read by `narrator` (`tag <id> narr`),
unless a character actually says them. A title, a sign or a word quoted inside a sentence is
narration too: `tag <id> narr` (the error for a forgotten one suggests it).

**Flags only.** To flag one narration segment without changing the run, leave voice, family,
nuance and intensity empty: `0006					uncertain`.

Lines may come in any order; they apply in the order of the segments. One line per id.

### 4.3 Flags

| Flag | On a quote | On a narration line |
|---|---|---|
| `shout`, `whisper`, `thought`, `incantation`, `reading` | how the quote is delivered (default `dialogue`) | delivery of the whole run (default `narration`); `reading` = a letter or a sign read out |
| `ref=<name>` | a voice reference to use (from the cast) | the same, for the whole run |
| `pov=<name>` | rarely useful | the run is a passage told by this character; give that character as the voice |
| `scene` | a new scene starts here | same (automatic after `***` and at the chapter start) |
| `pause=<seconds>` | extra silence before this segment (more than 0, at most 10) | same, this segment only |
| `ignore` | do not read this segment (a translator's note left in the book, a sound that adds nothing) | same, this segment only |
| `uncertain` | you are not sure of this decision | same, this segment only |
| `pronounce=<written>><spoken>` | say a word differently in this segment only (`pronounce=blah>uh`); `<written>` as the text is said, or as the book writes it (it then wins over the lexicon and the language rules) | same, this segment only |

Register flags, `ref` and `pov` describe a run: on a flags-only line they are refused (give a
full narration line instead). All other flags concern their own segment only.

A side of `pronounce=` that starts or ends with a space, or starts with a double quote (and a
`<written>` side holding a `>`), is written between double quotes, a double quote inside doubled
(`pronounce=" (">", "`).

`pronounce=` is looked for first in the text as it is said, after the lexicon and the
language rules (what you heard while listening: `pronounce=Euh>Hem`), and replaced there,
last, as it always was. A form the text as said does not hold, because the lexicon or the
rules changed it (a French `Hum` said "Euh", `M.` said "Monsieur", a name of
`lexicon.tsv`), is replaced in the segment's words as the book writes them: the rest of the
line is then read as it would be without it (`M. Siobhan` with `Siobhan>Chivonne` is said
"Monsieur Chivonne"; a stutter on the word is written out on the spoken form), and the
lexicon never rewrites what you wrote. A whole word is replaced as a word, any other form
wherever it appears. A line holding only that word keeps its own punctuation (`Pff…` with
`Pff>Pfff` is said "Pfff…"). `fullcast check` warns about a `pronounce=` found neither way,
or one the line could not take (`pronounce`): it would change nothing.

### 4.4 Operations: fixing the cutting

Operations run first, in file order; decision lines then use the ids they create.

```
split	<id>	<words starting the new part>	[<words starting another part> ...]
merge	<id>	<id>	[<id> ...]
tag	<id>	quote|narr|tag
```

- **split** cuts a segment before each quoted group of words. Quote a few words, enough to
  occur only once in the segment. Parts get letters: `split	0006	Typical` turns `0006`
  into `0006a` (`Pell shrugged.`) and `0006b` (`Typical, he muttered, ...`). `0006` no longer
  exists.
  A later split of `0006b` gives `0006ba`, `0006bb`. Parts keep the kind of the segment; only
  the first part keeps a `tag` mark. Use `tag` to change a part's kind.
- **merge** joins segments that follow each other in one paragraph. The result keeps the
  first id and the kind of the first piece that is not `silent` (words are never silent); the
  other ids no longer exist.
- **tag** sets what a segment is: `quote` (spoken: needs its own decision line), `narr`
  (narration: part of the run, e.g. a quoted title or a sign), `tag` (a dialogue tag).

Quoted words are matched inside the named segment, case and accents included, with these
equivalences only: any run of spaces is one space (no-break spaces included); ’ ‘ ` ´ are
`'`; “ ” „ are `"`; `…` is `...`; — – ― are `-`. Words that are absent, or present more than
once, are refused: quote more words. Never use character positions.

### 4.5 Errors

`fullcast annotate apply` refuses the whole file if anything is wrong, and lists every
problem at once with its line number (or the segment id for a missing decision) and a code.
Words you quoted are shown after the list (or kept in `build/private/` past `read_up_to`). Codes:
`syntax` (not tab-separated, unknown first field), `no_draft`, `draft_changed`, `unknown_id`,
`retired_id` (split or merged away; the message names the new ids), `duplicate`, `bad_family`,
`bad_intensity`, `no_family`, `no_voice`, `bad_flag`, `run_flag`, `narration_voice`,
`missing_decision` (a quote without a line, or narration with no narration line before it in
its scene; the message names the kind and, for a quote inside a sentence, suggests
`tag <id> narr`), `no_decision` (a line on a `silent` or `break` segment), `text_absent`,
`text_ambiguous`, `empty_part`, `not_word_boundary` (a split inside a word), `not_adjacent`,
`break`. Nothing is guessed. Fix the lines and
run it again.

### 4.6 Example

For the draft of section 3:

```
draft	e4946fc7090e
split	0006	Typical	he muttered	and hung
tag	0006b	quote
tag	0006c	tag
tag	0007	narr
0001	narrator	calm	quiet homecoming
0003	Ilse	anger	dry reproach	2
0005	Ilse
0006b	Pell	calm	resigned		whisper
0009	narrator	tenderness	warm morning
```

The split makes `0006a` (`Pell shrugged.`), `0006b` (`Typical,`), `0006c` (`he muttered,`)
and `0006d` (`and hung his coat by a book called`). `0006b` becomes a quote and gets Pell's
line; `0006c` is marked as a dialogue tag; the title `0007` becomes narration. `0002`, `0004`,
`0006a`, `0006c`, `0006d` and `0007` are read in the first narration run (calm, quiet
homecoming). `0005` repeats Ilse's anger. `0009` starts a new scene, since it follows `***`:
it must have its own narration line.

## 5. Final annotation (`annotations/<vol>/CC.json`)

Written by `fullcast annotate apply` only, one segment per line:

```json
{
  "format": 1,
  "volume": "vol03",
  "chapter": "07",
  "language": "en",
  "draft": "3a11c9022653",
  "segments": [
    {"id": "0003", "para": 2, "kind": "quote", "text": "\"You're late,\" ", "voice": "Ilse", "family": "anger", "nuance": "dry reproach", "intensity": 2, "register": "dialogue"},
    {"id": "0004", "para": 2, "kind": "narr", "text": "said Ilse. ", "dialogue_tag": true, "voice": "narrator", "family": "calm", "nuance": "quiet homecoming", "register": "narration"}
  ],
  "edits": []
}
```

Segment fields: `id`, `para` (paragraph index, 0 = heading), `kind` (`narr`, `quote`,
`silent`, `break`), `text` (exact slice, quotation marks and spaces included), `dialogue_tag`, `voice`,
`family`, `nuance`, `intensity`, `register`, `scene`, `pause_before`, `ref`, `pronounce`
(list of `[written, spoken]`), `ignore`, `pov`, `uncertain`. Fields at their default
(false, empty, none, intensity 1) are left out, except the first four. A program that needs
the words alone strips the outer quotation marks and a leading dialogue dash
(`fullcast.annotation.model.strip_marks`). Generation never writes into this file.

`edits` records every accepted review change (section 6), so that `validate` can tell an
intended text change from an accidental one.

## 6. Review (`annotations/<vol>/CC_review.tsv`)

Tab-separated, header line first:

```
id	field	before	after	reason	status
0005	text	froze again	is frozen again	smoother when spoken	accepted
0003	voice	Ilse	Marta	Marta speaks first in the source	proposed
0008	family	tenderness	sadness	the scene is a farewell	rejected
```

- `field`: `text`, `voice`, `family`, `nuance`, `intensity`, `register`, `ref`, `pov`,
  `ignore` (`true` or `false`).
- `before`: for `text`, words of the segment to replace (matched like quoted words in
  section 4.4, exactly once); for other fields, the current value.
- `status`: `proposed`, `accepted` or `rejected`. Only `accepted` rows are applied, by
  `fullcast annotate review`.
- A row whose `before` no longer matches refuses the whole file (nothing is applied). A row
  already applied is skipped: applying the file twice changes nothing. Rejecting a row after
  it was applied does not undo it: write the reverse change as a new row.
- `fullcast annotate apply` rebuilds `CC.json` from the decisions and so drops applied review
  changes; it refuses unless `--force`, after which you run `review` again.

## 7. Validation (`fullcast annotate validate <vol> <chapter>`)

Prints one line per issue: id, severity, code, message. Story text (the differing words,
unknown voice names) is shown after them for volumes you have read, and written to
`build/private/` past `read_up_to`. The exit code is 1 if there is any error.

| Code | Severity | Meaning |
|---|---|---|
| `text_mismatch` | error | the segments, with review changes undone, differ from the chapter text |
| `edit_mismatch` | error | a recorded review change no longer fits its segment |
| `missing_decision` | error | a segment without a voice or a family |
| `invalid_field` | error | unknown family, register or kind; intensity outside 1 to 3 |
| `unknown_voice` | error | a voice that is neither `narrator` nor a character `name` in `characters.json` (checked only when that file exists; see [casting](casting.md)) |
| `duplicate_id` | error | two segments with one id |
| `silent_text` | error | a `silent` segment holds words, which would never be read |
| `narrator_quote` | warning | a quote read by the narrator (often a quoted title: `tag <id> narr`) |
| `long_segment` | warning | over 2,000 characters: often a missing closing quotation mark |
| `orphan_tag` | warning | a dialogue tag with no quote just before it |
| `uncertain` | warning | a decision flagged `uncertain` |
| `text_edited` | info | text changed by an accepted review row |

## 8. Annotating well

- Read the whole draft before writing. Decide who speaks from the story, not from the
  position of the quote.
- The main narrator of a first-person story speaks aloud with their own character voice;
  their narration and inner thoughts are `narrator`, never `pov=` (section 4.2).
- Emotion is per quote for characters, per scene for the narration: a narration line at each
  real change of tone, not at each sentence.
- A passage told in the first person by another character: a narration line with that
  character as voice and `pov=<name>`, then a narration line back to `narrator` when the
  main narrator takes over again, even if a heading names them.
- Never change the text in decisions; propose text changes as review rows.
- When unsure, give your best decision and add `uncertain`.

## 9. Assembled chapters (`build/chapters/<vol>/CC.wav`, `CC.timeline.json`)

`fullcast assemble <vol> [chapters] [--no-relisten]` puts each chapter together from its
stored takes, once every take is made. The chapter is a mono 32-bit float WAV at the takes'
rate. Each take, already trimmed (a speech tag already cut from its carrier), is brought to
-22 LUFS (peaks above 0.8 softly limited) and follows the silence the plan gives it, cut to
whole samples (`int(rate * pause)`). A speech tag gets instead the gain of the takes of its
voice around it: the nearest one before it and the nearest one after it in the chapter, tags
left out, their mean in dB (its own gain when the chapter has none): it keeps the drop of a
tag said behind its line. No gain is applied to the chapter as a whole.

A take's gain is measured once, when the worker stores the take, and kept in its record
(`build/takes/<key>.transcript.json`, field `gain`: the level and measure it was made for, and
the gain, `null` for a take left as it is). A take whose words differ from its text also has
`forced`: per expected reading, `{"text", "words": [[token index, expected, heard,
probability], ...]}`, Whisper's probability of each expected word at stake given the sound
(skills/reference/checks.md; added to older records by `fullcast audit <vol> --complete-records`). A take
whose voice was measured has `voice_distances`: `{"whole", "worst_window", "seconds",
"centre"}`, the cosine distances of the whole take and of its worst 1.2 s to the centre of its
voice's references, the seconds of audio measured, and a print of that centre (16 hex digits
of the references' contents: it changes when a reference is added, removed or replaced, never
for a name or an order). Distances with two prints do not compare. `bound`, when present, is
the bound the whole take was judged by when it was made (skills/reference/checks.md); distances added
afterwards have none. The field is absent for a
take under 0.25 s, a voice without a reference, and older records until `--complete-records`;
a record without it is valid, and one whose field cannot be read counts as without it. The
distances of every take are gathered in `build/cache/voice_distances.json` (take keys, sizes,
times, numbers and prints only), a cache made again when it is missing. The page keeps what it reads and works out in
`build/cache/page_index.sqlite` ([the local page](../../docs/developing/local-page.md)), a cache too, that no command reads. A take stored before gains were kept is measured at
its first assembly and its gain cached in `build/cache/take_gains.json`. Chapters are assembled
several at once; the bytes are the same as one after the other.

Refused before anything is written: a chapter with no takes, a take not made (its key is
listed; counted only past `read_up_to`), a take that cannot be read (cut short, malformed),
takes at several rates, and a chapter too long for one WAV file (about 6.2 h at 48 kHz).

`CC.timeline.json` says where each take is. It holds hashes, segment ids and numbers only,
never text, and is the input of the music step:

```json
{
 "format": 2,
 "volume": "vol03",
 "chapter": "07",
 "rate": 48000,
 "audio": "07.wav",
 "audio_size": 1267258,
 "audio_mtime_ns": 1797000000000000000,
 "samples": 316800,
 "seconds": 6.6,
 "takes": [
  {"key": "4f0c…", "mark": "91d2…", "segment_ids": ["0001"], "pause": 0.0, "start": 0.0,
   "end": 2.1, "start_sample": 0, "end_sample": 100800},
  {"key": "9a2e…", "mark": "07be…", "segment_ids": ["0002", "0003"], "pause": 1.0,
   "start": 3.1, "end": 6.6, "start_sample": 148800, "end_sample": 316800}
 ]
}
```

- `audio_size`, `audio_mtime_ns`: the size and modification time of the chapter file the
  timeline describes. The audio and the timeline are each written in full, then renamed, the
  audio first; a reader must refuse a pair where these do not match the audio (an assembly
  interrupted between the two renames): `fullcast.assembly.chapter.read_chapter` does.
- `key`: the take's cache key (`build/takes/<key>.wav`). `mark`: a hash of the take's audio,
  which changes when a take is made again under the same key.
- `segment_ids`: the annotation segments read in the take, in order. Neighbours of one voice
  merged into one take share it; a long segment cut at sentence ends gives several takes with
  the same ids, one after the other.
- `pause`: seconds of silence before the take (0 for the first). `start`, `end`: seconds from
  the start of the chapter, `end` excluded. `start_sample`, `end_sample`: the same in samples,
  exact; the seconds are rounded to the microsecond.

## 10. Extracts to relisten (`build/relisten/<vol>/CC/`)

After each assembly, the places worth hearing again, each from the end of the take before it
to the start of the take after it (both junctions, pauses included), with one more second on
both sides; one file per extract (`001-tag.wav`, `002-below_threshold+changed.wav`...):

- `tag`: a speech tag, any of them: cut from behind its line (a cut too early or too late is
  heard there), or said alone when no take of its line cut clean (the audit lists those under
  `to_listen`; the extract does not tell the two apart);
- `below_threshold`: a take kept under the threshold;
- `changed`: a take that is not the one offered at the same place the last time extracts were
  written (a retake, a take made again), whose pause changed, or that follows a removed take.
- `suspect`: one of the volume's most suspect takes by sound, as `fullcast audit` lists them
  (section 11); only the audit writes these, keeping what was offered before.

Neighbouring places are merged up to 30 s; a longer run gives several extracts (one take
longer than that alone is given whole with its margins). A first assembly, or one whose
changed places would together take half the chapter or more to hear, has no `changed`
extracts: the chapter is new and is to be listened to whole (`whole_chapter`, and a line on
screen); tags and takes under the threshold are still offered. If writing the extracts fails,
none is left, and the changes stay to be offered next time.

`relisten.json`: `{"whole_chapter": true, "extracts": [{"file", "kinds", "segment_ids",
"start", "end"}, ...]}`. `listened.json` records what was last offered; it is replaced only
when extracts are written, so the changes of an assembly made with `--no-relisten` are offered
by the next one. Each assembly removes the previous extracts, with or without new ones. File
names hold a number and the kinds only.

## 11. Audit of a volume (`fullcast audit <vol> [--retake] [--complete-records]`)

Words said wrong across a volume, from the transcripts stored with the takes (no new
transcription). The screen shows counts. The details go to `build/audit/<vol>.json`, or to
`build/private/` past `read_up_to`: each line to retake with its findings, the warnings,
counts per word and per voice, and the place of each finding in the assembled chapter when the
chapter is assembled from the current takes (`in_chapter`, seconds). `produce` writes this
file again once the chapters are assembled, so its places are those of the chapters it
leaves. A finding has a `kind` (`replaced`, `swallowed`,
`doubtful`, `extra_start`: words heard before the first word expected), the `expected` and `heard` words, Whisper's `probability` and a `weight`; a take
whose findings weigh 2 or more is a line to retake. Each finding is listed once; a take heard
at several places (the same line in two chapters) is audited once and lists them all in
`places`, and its retake serves all of them. `by_word`, `by_kind` and `by_voice` count the
findings that weigh. `voices` lists the voices whose takes were measured against the references
they have now: `voice`, `measured` (takes of the volume of 1.5 s or more) and `beyond` (those
past the bound), then the bound: `history` (takes of the whole project it comes from), `usual`,
`spread`, `bound`, and `own` (false: the fixed bound). The screen gives their totals in one line.
`chapters_without_places` lists the chapters whose audio and timeline do
not match (an interrupted assembly), or whose timeline holds other takes than the plan (a
retake since the assembly): their findings have no `in_chapter`, and the screen says to
assemble them again. Not findings:
respelled words (`lexicon.tsv`) heard as any of their forms, accents aside; number words heard
as digits (the other words of the span still judged), homophones, and interjections heard in
front of a line, when the language gives them (French does);
otherwise digits heard for words are warnings that never weigh. `to_listen` lists the takes
kept with a note only an ear can judge: a speech tag spoken alone, without its line, because
no take of the line gave a clean cut (`reason`: `tag_alone`; with `chapter`, `segment_ids`,
`places`, `key`, `voice` and `in_chapter` when assembled); the screen gives their count.
`to_listen` also lists the volume's most suspect takes by sound (`reason`: `suspect`), highest
first: the sum of the old glitch scan's deviations, read from each take's record, never
measured again. The voice's distance to the centre of its references, whole and on its worst
1.2 s (`max(0, distance - 0.45) * 4`, `max(0, distance - 0.6) * 2`; for a voice with a drift
bound of its own, skills/reference/checks.md, and a take of 1.5 s or more, the first is `max(0, distance - bound) / spread * 0.25`, a
spread under 0.02 counting as 0.02 and the weight being provisional), the pace over the
voice's median (`max(0, pace - 1.6)`), the share of hissing loud frames (`hiss * 3`), and for
a take over 1.5 s its score as the rule stands now (`max(0, 0.85 - score)`). The record keeps
the sound values only as notes, past their bounds (distance 0.6, pace 1.6, hiss 0.3): under
those, they add nothing. Each gives `suspicion` and its non-zero `parts` (`[code, value]`); a
take of suspicion 0 is never listed. `[engine] suspects` sets how many (20 by default; 0: none).
The audit then writes again the extracts to relisten of each chapter assembled from its current
takes, with these as `suspect` (`listened.json` untouched, what was offered stays offered), and
the local page shows each with its suspicion and parts beside its extract.
`--retake` asks a retake of every line found (`retakes/<vol>.json`). Exit code 1 when takes of the volume are not made
(the audit is incomplete), 0 otherwise.

## 12. The book (`build/m4b/<vol>.m4b`) and its cover (`covers/<vol>.jpg`)

`fullcast produce` puts every chapter of a volume into one m4b: mono AAC at 96 kbit/s, the
whole book brought to -16 LUFS (integrated) with its peaks kept under -1.5 dB, two seconds of
silence between chapters (before an ending with music: its `ending_gap_s`, 0 by default). A volume with music under a chapter makes a stereo book instead (unless produced with `--no-music`),
its voice at the gain of the voice alone ([music.md](music.md#the-book)). It is encoded by the engine, with ffmpeg, without the GPU. A chapter is taken only if its audio and timeline match (section 9) and it holds the
takes of the current plan, in order; a volume with a chapter missing is never encoded.

- **Chapters**: one per annotated chapter, at the place its timeline gives (in a stereo
  book, a chapter with music starts where its mix starts), titled by its
  kept section of `text/<vol>/chapters.toml` (the section whose `file` is the chapter's
  text), or `Chapter 7` without one. A volume with bookends (`music/bookends.toml`) puts
  them in the book's order in a stereo book (opening, quote, the text, ending, titled by
  their `titles`), and leaves all three out of a book of the voice alone
  ([music.md](music.md#the-book-with-its-bookends)).
- **Tags**: `title` (`book_title` of `chapters.toml`, or `<title> - vol03` from
  `project.toml`), `album` (the work's title), `artist` and `album_artist` (its author),
  `genre` (`Audiobook`), `track` (the volume number), and the audio track's language (ISO
  639-2, `fra` for `fr`). A work of one book (`single_volume`) has its title alone, and no
  `track`. A work of more than one volume also has `grouping`,
  `<title> #<number>` (`Orchard #3`): Audiobookshelf reads it as the series and the place of
  the book in it. This tag alone never makes a book again: a book already made, or made when
  the work had one volume, gets it the next time it is made.
- **Cover**: optional, one per volume: `covers/<vol>.jpg`, `.jpeg` or `.png` at the project
  root (the first found, in that order). A JPEG is put in as it is, any other picture made a
  JPEG. Without one the book is made without a cover and `produce` says where to put it.
  New projects keep `covers/` out of git, like `voices/` and `source/`: cover art is not
  yours to publish.

An earlier `build/m4b/<vol>.m4b` is moved to `build/m4b/archive/<vol>.<date-time>.m4b`
(the date and time it was last written) before the new one takes its place; with
`[project] output_dir`, the copy there, `<output_dir>/<title> - <vol>.m4b` (`<title>.m4b` for a work
of one book, `single_volume`), is archived the same way in `<output_dir>/archive/`. The optional `[project] output_name` gives the copy
another path relative to `output_dir`, for instance
`output_name = "Volume {number:02d}/{title} - Volume {number:02d}.m4b"`: it ends in `.m4b`,
stays under `output_dir` and takes `{title}`, `{vol}` (`vol07`) and `{number}` (7); its
folders are created, and an earlier copy is archived in `<output_dir>/archive/` under the
copy's file name. Nothing is ever overwritten. A book made again with the
same bytes as the one in place leaves it untouched, and nothing is archived.

## 13. Requests to the owner (`review/requests/<id>/`)

What the AI asks the owner to hear or decide in the review page: an agent writes a request
file, runs `fullcast request new <file.json>`, and reads the answer once it is given. The
page only records; applying the answer (the lexicon, the decisions, retakes) stays the
agent's work. `review/` is a durable folder of the work, not `build/`: answers are the owner's
decisions.

| File | Written by | What it holds |
|---|---|---|
| `review/requests/<id>/request.json` | `fullcast request new`; `fullcast request close` adds `closed_at` | the request as checked, with the opaque name of each sound |
| `review/requests/<id>/media/` | `fullcast request new` | a copy of each sound, named `<opaque name>.<ext>` |
| `review/requests/<id>/draft.json` | the page | an answer being given, saved as the owner goes; removed on submission |
| `review/requests/<id>/answer.json` | the page | the submitted answer, with the key |

The id sorts by creation time (`20261219-143005-123456-a3f9`: date, time to the microsecond
in UTC, four random hex digits). `fullcast request new` prints it alone on one line.

### 13.1 The request file

UTF-8 JSON, one object. Unknown keys are refused. Every problem of the file is named at once
and nothing is made of a refused request.

| Field | Required | What it holds |
|---|---|---|
| `kind` | yes | `listen` (sounds to hear), `choice` (facts and options), `voice` (a voice to approve or refuse in the Voices tab), `transition` (music: a transition to keep or refuse, see [music.md](music.md)) |
| `title` | yes | a short text, at most 500 characters (shown as one line) |
| `volume` | no; yes for `voice` | `vol03`... the volume the request is about (a `voice` request is answered in the Voices tab of its volume) |
| `anonymous` | no, `false` | `true`: holds nothing of the story (no name, no text of the plot, sounds chosen to reveal nothing), so it may be shown past `read_up_to` |
| `blind` | no, `false` | `listen` only (refused for any other kind): the page hears the variants of each item in an order drawn at creation, without their labels |
| `voice` | `voice` only | the voice of `cast.json` the request is about, at most 200 characters |
| `items` | yes | the list of things to answer: at least one for `listen`, `choice` and `transition`, none for `voice` (an empty list: the Voices tab plays the voice's own references, never sounds of a request) |

An item:

| Field | For | What it holds |
|---|---|---|
| `id` | all | letters, digits, `-`, `_`, `.`, 1 to 64; unique in the request |
| `question` | all | the question shown above the item, at most 10,000 characters |
| `select` | all | `one` (the default), `several`, or `none` (nothing to choose: defects and a remark only; not for `choice`) |
| `facts` | all, optional | rows shown as a small table: `[{"label": ..., "value": ...}]`, each text at most 10,000 characters |
| `variants` | `listen`, `transition`; `choice`, optional | at least one sound (exactly one for `transition`): `[{"label": ..., "audio": ...}]`, labels unique in the item, at most 200 characters |
| `defects` | `listen`, `transition`, optional | labels the owner may tick on each variant, such as `"noise"`, each at most 200 characters |
| `options` | `choice` | at least one: `[{"id": ..., "text": ...}]`, ids written like item ids, texts at most 10,000 characters |
| `other` | `choice`, optional | `true` (the default): the owner may answer with a text of their own instead |
| `transition` | `transition` | the registry entry asked about, `x` and five digits ([music.md](music.md)) |
| `splices` | `transition` | where each splice falls in the sound, in seconds, increasing, at least one |

Every item always takes a remark. **Sounds**: WAV, FLAC, MP3 or M4A, told by the extension
and checked by the first bytes of the file; a missing, unreadable or other file refuses the
request. A path is either relative **to the work's folder** (the folder of `project.toml`,
not the current folder nor the folder of the request file) or absolute. A path that is
neither plainly is refused as ambiguous: starting with `~`, a drive without a root
(`C:take.wav`), a root without a drive on Windows (`/take.wav`, `\take.wav`). Each sound is
copied into `media/` under an opaque name drawn at creation (12 hex digits); the page
receives those names only, never the source file name. In a blind request, the variants of
one item must share one format (a blind item with, say, a WAV and an MP3 is refused: the page
would tell them apart), and they are copied in the order drawn, so nothing on disk follows the
order given.

A `listen` request, blind:

```json
{
  "kind": "listen",
  "title": "Which take of the miller's line?",
  "volume": "vol03",
  "blind": true,
  "items": [
    {
      "id": "line-1",
      "question": "Which take sounds right?",
      "defects": ["noise", "wrong word"],
      "facts": [{"label": "Line", "value": "The miller counted his sacks twice."}],
      "variants": [
        {"label": "seed 42", "audio": "build/takes/vol03/07/0012-42.wav"},
        {"label": "seed 7", "audio": "build/takes/vol03/07/0012-7.wav"}
      ]
    }
  ]
}
```

A `choice` request:

```json
{
  "kind": "choice",
  "title": "How should the river's name be read?",
  "volume": "vol03",
  "items": [
    {
      "id": "term-1",
      "question": "Which spelling should the voice read?",
      "facts": [
        {"label": "Original", "value": "Velmarra"},
        {"label": "Official translation", "value": "Velm Water"}
      ],
      "options": [
        {"id": "keep", "text": "Velmarra"},
        {"id": "translate", "text": "Velm Water"}
      ]
    }
  ]
}
```

A `choice` item may carry sounds (`variants`, checked and copied as those of `listen`). They
are only played, each under its label, shown from the start (a choice is never blind): the
answer is still one of the `options` (or `other`), with no defects and no key.

```json
{
  "kind": "choice",
  "title": "Same melody?",
  "anonymous": true,
  "items": [
    {
      "id": "t0012-t0031",
      "question": "Do these two play the same theme?",
      "other": false,
      "variants": [
        {"label": "t0012", "audio": "build/music/listen/t0012-0-1440000.flac"},
        {"label": "t0031", "audio": "build/music/listen/t0031-0-1440000.flac"}
      ],
      "options": [
        {"id": "same_theme", "text": "Same theme"},
        {"id": "same_recording", "text": "Same recording"},
        {"id": "different", "text": "Different"}
      ]
    }
  ]
}
```

A `voice` request (answered by the approval or refusal made in the Voices tab):

```json
{"kind": "voice", "title": "Approve the ferryman's voice", "volume": "vol03", "voice": "Ferryman", "items": []}
```

A `transition` request has items with variants, each with exactly one sound, `select` `one`,
no `options` nor `other`, plus `transition` and `splices`; it is answered by keeping or
refusing (see [music.md](music.md)). One stored as given by an older version is read without
its items: the page says it cannot show it, and it cannot be answered.

**Spoilers.** A request on a volume past `read_up_to`, or on no volume while `read_up_to` is
set, is hidden from the page (which counts it only) unless it is `anonymous`; since the page
could then never open nor answer it, `fullcast request new` refuses to make one that is not
`anonymous` (in fixed words, nothing of the request). A `voice` request past `read_up_to` is
refused even when `anonymous`: its voice is answered in the Voices tab, which shows counts only
for such a volume. One made before the boundary was set or
lowered stays: in the terminal, `fullcast request list` gives its id, kind, state, volume,
`anonymous`, creation time and `hidden: true` (no title), and `fullcast request show` its
id, kind, state and volume only; `show` writes the rest to `build/private/` and prints the path. The same holds for the
problems of a refused request file on such a volume.

### 13.2 The answer (`answer.json`)

The page saves drafts as the owner answers, then submits. A submission needs every item
answered or explicitly skipped; a submitted or closed request takes no more answers (make a
new request for a second round). `answer.json` is written once, whole:

```json
{
  "format": 1,
  "request": "20261219-143005-123456-a3f9",
  "submitted_at": "2026-12-19T14:41:07+00:00",
  "items": {
    "line-1": {
      "skipped": false,
      "chosen": ["9f2c41d07a3b"],
      "defects": {"5be0a7c3e911": ["noise"]},
      "remark": "a little fast",
      "chosen_labels": ["seed 7"],
      "defects_by_label": {"seed 42": ["noise"]}
    }
  },
  "key": {
    "line-1": {
      "5be0a7c3e911": {"label": "seed 42", "source": "build/takes/vol03/07/0012-42.wav", "position": 1},
      "9f2c41d07a3b": {"label": "seed 7", "source": "build/takes/vol03/07/0012-7.wav", "position": 2}
    }
  }
}
```

Per item: `skipped`; `chosen`, the opaque names of the variants or the ids of the options
chosen (`one`: exactly one, or `other` alone; `several`: at least one; `none`: nothing);
`other`, the owner's own text (a `choice` item that allows it), at most 10,000 characters;
`defects`, the labels ticked per variant; `remark` (may be empty), at most 10,000 characters. A `transition` item's
`chosen` is `["keep"]` or `["refuse"]`, and so is its `chosen_labels`. A `choice` item with
sounds is answered as one without. For an item of another kind with variants, `chosen_labels` and
`defects_by_label` give the same by label, and `key` maps each opaque name to its label, its
source (relative to the work's folder when inside it) and its place in the order the page
gave (`position`, from 1). A `voice` request adds `"decision": "approved"` or `"refused"`.
`draft.json` has `format`, `saved_at` and the same `items` (and `decision`), without the key, and may be partial.

### 13.3 Commands

- `fullcast request new <file.json>`: check and make the request; prints its id.
- `fullcast request list [--open | --answered] [--json]`: every request, oldest first, with
  its state (`open`, `answered`, `closed`); one whose `request.json` cannot be read is listed
  with its id and the state `unreadable` (without a filter), and the others still are.
- `fullcast request show <id> [--json]`: the request and, once submitted, the answer with its
  key. The labels and sources of a blind request appear only once it is answered.
- `fullcast request wait <id> [--timeout S]`: return when the request is answered (exit code
  0); exit code 3 when `S` seconds pass first, 1 if it is closed without an answer, 4 at once
  for a request the page hides (past `read_up_to` and not `anonymous`: one made before the
  boundary moved), which nobody can answer there: ask in chat, then close it.
- `fullcast request close <id>`: done with it; the page shows it closed and takes no more
  answers. Closing twice changes nothing.

## 14. Remarks on takes and voices (`review/remarks.jsonl`)

A remark is a free text left on one take or one voice, in the page or, on a take, with
`fullcast remarks at --note` or `fullcast remarks bookmarks`. All write `review/remarks.jsonl`
in the same way: whole, atomically, with the new remark last (one JSON object per line, oldest
first). Nothing else writes to it, not even by appending a line:

```json
{"id": "20261219-150210-004211-1c7e", "at": "2026-12-19T15:02:10+00:00", "volume": "vol03", "chapter": "07", "segment_id": "0012", "take": "9f2c41d07a3be861", "mark": "5ad0e2c94f17b380", "text": "The miller sounds sleepy here."}
```

`volume` is `vol` and a number, `chapter` its number as written in the annotations (`07`),
`segment_id` the segment the take starts with, `text` at most 10,000 characters. `take` is the
key of the take the remark was left on, as the chapter's timeline names it (section 9), and
`mark` the mark of its audio there; `part` (from 1) is added for a take that is one part of a
line cut into several takes. With them the page and `fullcast remarks list` tell when the take
was made again since the remark. A line written before these three fields keeps working: its
take is the first one that starts with `segment_id`. A truncated last line, or one without a
volume, is skipped when read.

A remark made of a bookmark of Audiobookshelf has two more fields, `source`
(`"audiobookshelf"`) and `bookmark`, which bookmark it is, as the server gives it: `item` (the
library item's id), `time` (seconds in the book), `createdAt` (milliseconds, null when the
server gives none). They only keep a bookmark from being imported twice. Its `text` is the
instant in the book, then the bookmark's title:

```json
{"id": "20261226-101500-300410-5b0d", "at": "2026-12-26T10:15:00+00:00", "volume": "vol03", "chapter": "07", "segment_id": "0012", "take": "9f2c41d07a3be861", "mark": "5ad0e2c94f17b380", "text": "[3:12:40] Brann too loud", "source": "audiobookshelf", "bookmark": {"item": "li_4f1c", "time": 11560, "createdAt": 1766700000000}}
```

A remark left at an instant of the finished book, by a bookmark or by `fullcast remarks at
--note`, has a field `doubts` when its take may not be the one that was heard: a list of one or
more of these codes. Without a doubt there is no such field, and a remark without it (any
written before it existed) says nothing about it:

| Code | Why the take is not certain |
|---|---|
| `older_book` | the book was older than its chapters when the remark was made: the take is that of the chapters |
| `approximate` | no take is said at that instant (a silence, music alone: the nearest one), or it is in an opening or an ending with music (a guess) |
| `remade_book` | bookmarks only: `build/m4b/<vol>.m4b` was made after the bookmark (`createdAt`), so the instant may fall on another line now |

A remark on a voice (the Voices tab, when the owner refuses a voice) names the volume and the
voice as `cast.json` names it, and no chapter or segment:

```json
{"id": "20261219-151104-118020-77ab", "at": "2026-12-19T15:11:04+00:00", "volume": "vol03", "voice": "Gate guard", "text": "Too young for a veteran; try a lower recording."}
```

`voice` is 1 to 200 characters without control characters. Such a remark changes nothing in
`cast.json`; while it is open, the voice is refused in that volume and `fullcast cast check`
reports it (kind `approval`). The AI reads it and changes the voice's references; the owner
approving the voice in the page marks it done. The agent deals with a remark (the `listening-feedback`
skill sorts it: an isolated defect, a rule of the work, of the language or of the engine),
then marks it done; done ids go to `review/remarks_done.json` (`{"done": [ids]}`), so
marking a remark done never rewrites the remarks.

- `fullcast remarks list [--json]`: the remarks not marked done (a remark on a voice is listed
  as `vol03 voice <name>`). A remark on a take whose take was made again since (another key or
  mark in the timeline now, or no take of the chapter left for it) says so on its line
  (`take_changed`: true in JSON; false when it is the same take, null when the remark names no
  take or its chapter cannot be read). One whose take was not certain when it was left says why
  on its line (`doubts` in JSON). For a volume past `read_up_to`, the text (and a voice's name) is
  written to `build/private/` and the line gives its path (`text_file` in JSON) instead.
- `fullcast remarks at <vol> <time> [--note TEXT]`: the take heard at an instant of the finished
  book (`1:02:03`, `62:03`, `3723` or `1h02m03`): its chapter, the instant in it as the page's
  chapter player counts it (the music before the voice left out), its number, segments and key,
  its voice, its text, and what to add to the page's address to open its chapter. The chapters
  are laid out as the book lays them (section 12), from their files as they are now. It says when
  no take is said at that instant (the nearest one is given), when the book is older than its
  chapters, and that in an opening or an ending with music the take is a guess. An instant past
  the end, or a chapter not assembled, is refused. `--note` leaves a remark on that take, the
  same as one left in the page, with its `doubts` if any. For a volume past
  `read_up_to`: ids and numbers only, and `--note` is refused, as in the page.
- `fullcast remarks bookmarks [--dry-run]`: makes a remark of each bookmark you left in
  [Audiobookshelf](https://www.audiobookshelf.org) while listening, on the take heard at its
  instant (found as `remarks at` finds it). It prints the counts, then a line per bookmark
  imported: volume, instant, chapter, take, title, and says when the book was made again since
  the bookmark; the remark keeps it (`doubts`). `--dry-run` shows the same and writes
  nothing. A bookmark already imported is not taken again, even once its remark is marked done
  or its title is changed. One past the end of its book, or in a volume whose chapters are not
  all assembled, is counted and left out; run the command again once the volume is assembled.
  For a volume past `read_up_to`, the bookmark is imported and its title is not shown.
  - **The address** goes in `project.toml`, http or https, with a path if the server has one:

    ```toml
    [audiobookshelf]
    url = "https://abs.example.org"
    ```

  - **The token**, an API key of your Audiobookshelf user, is read from the environment variable
    `AUDIOBOOKSHELF_TOKEN` and is never written, shown or logged. On Windows, add it under "Edit
    environment variables for your account", then open a new terminal. With an `http` address
    it crosses the network unencrypted: keep that for your own network.
  - **Which book is which volume**: the item one of whose files has the file name of the copy
    `produce` puts in the library (`[project] output_dir` and `output_name`, section 12), its
    folder and the case ignored. Bookmarks of other books are counted and left alone. The file
    name must therefore differ from one volume to the next.
  - The server is only read (GET requests, 20 s at most without an answer). A redirection is
    refused, for it would be given the token: write the final address. No proxy is used.
- `fullcast remarks done <id>`: mark one done; twice changes nothing.

## 15. The machine's settings (`machine.json`)

Settings of the machine rather than of a project, shared by every project of the user: the
GPU guard of [produce](produce.md), the folder of the Windows engine
([install](../../docs/developing/engine.md), section 4), and that of the voice bank (section 17). The file lives beside the per-user GPU lock:
`%LOCALAPPDATA%\fullcast\machine.json` on Windows, `$XDG_STATE_HOME/fullcast/machine.json`
(or `~/.local/state/fullcast/`) elsewhere; `fullcast guard status` prints its path. Every key
is optional:

```json
{"guard": {"enabled": true, "interval_seconds": 3, "busy_percent": 25, "busy_memory_gb": 1.5,
           "busy_memory_percent": 5, "busy_readings": 3, "clear_seconds": 120,
           "ignore": ["obs64.exe"], "always_busy": ["somegame.exe"]},
 "engine": {"folder": "D:/fullcast-engine"},
 "voice_bank": {"folder": "D:/voice-bank"}}
```

- `enabled`: the switch, set by `fullcast guard on` and `fullcast guard off`. Absent: never
  set, and a project with `[gpu] pause_for_games = true` is guarded.
- `interval_seconds`: one reading every this many seconds (1 to 60).
- `busy_percent`, `busy_memory_gb`, `busy_memory_percent`: a program is busy at
  `busy_percent` of the card's `3D` engine (1 to 100), or with `busy_memory_gb` of its memory
  (in 10^9 bytes, 0.1 to 1000) and `busy_memory_percent` (0 to 100).
- `busy_readings`: busy readings in a row before the work pauses (1 to 100);
  `clear_seconds`: time without one before it resumes (0 to 86400).
- `ignore`: program names never counted; `always_busy`: program names that pause the work
  while they run, whatever they use (a game the readings miss). Case does not matter, nor a
  final `.exe`: `somegame`, `SomeGame.exe` and `somegame.exe` name the same program. The
  names in a project's old `[gpu] games` are compared the same way.
- `engine.folder`: where `fullcast engine install` put the engine that runs without Docker.

Running work reads the file at each reading. It is written atomically and the keys a writer
does not know are kept. A missing file, or a wrong value, counts as the default for what
cannot be read, never as an error; so does a number outside its range (`busy_percent: 0`
would pause for ever, an interval near 0 would never rest). A file that exists but cannot be
read (it does not parse, it is no JSON object, another program keeps it open) counts as the
default rule with the guard **on** (not as "never set"), and `fullcast guard status`, the
page's Guard tab and every run at its start (`note: ...`, event `guard_settings_unreadable`)
say so; the switch (`fullcast guard on|off`, the page) then refuses to write, so that nothing
the file holds is lost: correct the file, or delete it to start from the defaults. A file
saved with a UTF-8 byte order mark is read as any other.

## 16. Commands started from the local page (`build/jobs/<job id>.log`)

A command started from the [local page](../../docs/developing/local-page.md) (`fullcast produce <vol>`, including a
retake, `fullcast audition <vol>`, `fullcast music record` or `fullcast music render <vol> <CC>`)
runs on its own, detached from the page's server: closing the page or stopping `fullcast ui` does not stop
it. What it prints, errors included, goes to `build/jobs/<job id>.log`, a plain UTF-8 text
file whose first line is the command run, such as:

```
$ fullcast produce vol03 --project C:\Books\my-work
```

The job id is the start's date and time in UTC and six random hexadecimal digits
(`20261219-101500-3fa2c1`). The page shows the log's path, and the command's exit code once it
has ended, for as long as its server runs; the file stays after that, and nothing removes it.
Past `read_up_to`, the command prints what it prints on a console: numbers, step names and
paths, its details in `build/private/`.

## 17. The voice bank

Voices kept outside every work ([guide](../../docs/voice-bank.md)), in one folder per machine, named in
`machine.json`. Each recording is there once, whatever the number of voices and works that play it.

```
sounds/
  3f2a9c1e5b7d8a90.wav
  3f2a9c1e5b7d8a90.txt
  3f2a9c1e5b7d8a90.check.json
gate-guard-1a2b3c4d/
  entry.json
works.json
```

`sounds/` holds the recordings. A name is the first 16 characters of the sha256 of the file, and its
suffix. Beside a sound, as beside a reference of a work: its transcript (`.txt`, none when it came from
a `timbre_only` voice without one), the only place its words are kept, and the measures and warnings of
`fullcast cast add` (`.check.json`), without the recording, the window, the parts, the media item or the
volume it was made from.

**In a work**, a value of `refs` in `cast.json` may be `bank:<sound>`
(`"calm": "bank:3f2a9c1e5b7d8a90.wav"`): this file of `sounds/`, read there by every command and by the
engine. Take keys and approvals follow the content, not the place: they hold when a recording enters the
bank or comes back. A bank or a sound that is not there is a missing reference (`ref_file`) of `cast
check`. No command on a work writes over a sound or removes one: `fullcast cast add` writes its file in
the work, and the key then names it.

An entry is a folder with one file, the voice. The folder's name is its id: the label made plain and the
start of the digest of its content.

```json
{"label": "Gate guard", "description": "old man, gravelly, slow", "language": "en",
 "timbre_only": false, "lora": false, "rights": "recorded by me", "digest": "1a2b3c4d...",
 "source": {"work": "The Salt Road", "voice": "Gate guard", "date": "2030-01-02"},
 "refs": {"calm": {"sound": "3f2a9c1e5b7d8a90.wav", "seconds": 8.4}}}
```

- `refs`: by key, the sound the voice played (its lender's, when it borrowed them), and its length when
  the file says it. Two keys, or two entries, may name the same sound.
- `lora`: `true` when the voice played with a LoRA, which stays in its work.
- `source.voice` is `null` for a voice past `read_up_to`. Such an entry needs a `--label`; a label, a
  description or rights holding the voice's name, or that of a character it reads, are refused. The
  commands and the page then say only the work and that the voice is not read yet, and show neither
  its transcripts nor the keys of the work's own (`ref-02` in their place). `entry.json` and `sounds/`
  hold them, for the voice to be used: do not show them to the owner.

What an entry plays is never changed by the tool: adding the same content again makes no other entry, and
a voice that changed makes one. `fullcast bank edit` corrects its words; the id stays. For a voice past
`read_up_to`, it cannot check them against a name the bank does not hold: never write one.

`works.json` lists the title and the folder of each work that `add` or `use` linked (`{"works": [{"title":
..., "folder": ...}]}`). `remove` reads the `cast.json` of each one; a work that moved is not found, and
is said so.

| Command | What it does |
|---|---|
| `fullcast bank folder [<path>]` | show the folder, or set it (made if needed; refused inside a work) |
| `fullcast bank add <voice> [--volume V] [--label T] [--describe T] [--rights T]` | move a voice of the work, as it plays now (in volume `V`), into the bank. Every reference of `cast.json` that played those files then reads the bank, and the files leave the work. Refused, with nothing moved, when the bank has another transcript for a recording, or while a volume of the work is produced |
| `fullcast bank list [--language L] [--search WORDS] [--json]` | the entries: id, label, language, keys, length, description |
| `fullcast bank show <entry>` | everything, with the paths of its sounds |
| `fullcast bank use <entry> <voice> [--volume V]` | make a voice of the work read it, without a copy ([casting](casting.md), section 6) |
| `fullcast bank detach <voice> [--volume V]`, `fullcast bank detach --all` | copy the recordings a voice reads (in the block of `V` alone), or every voice, back under `voices/`. Only the voice asked for is rewritten |
| `fullcast bank edit <entry> [--label T] [--describe T] [--rights T]` | correct the words of an entry |
| `fullcast bank remove <entry> [--yes]` | say what would go, or remove it: the entry, and its sounds that no other entry names and no work of `works.json` reads |
