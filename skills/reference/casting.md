# Casting: characters, voices and reference recordings

The voice model hears the emotion of a line only through its reference recording. Casting
chooses that recording for every line, and it never falls back on its own: when a line has no
reference for its emotion, `fullcast cast check` reports it, and a person either adds a
reference or writes a fallback for that voice. Every example below is invented.

Three files at the root of the project:

| File | What it holds |
|---|---|
| `characters.json` | who speaks, and which voice reads each character in each volume |
| `cast.json` | for each voice, its reference recordings and settings, with per-volume exceptions |
| `nuances.tsv` | annotated nuances that point to a reference key |

`fullcast new` creates an empty `cast.json` and a commented `nuances.tsv`, but no
`characters.json`, on purpose: until it exists, `fullcast annotate validate` does not check
voice names, so annotations can be tried before anyone is listed. Write it once the speakers
are known (the plugin's skill `new-audiobook` writes `{"characters": []}` and its summarizer
agent adds the speakers it meets); from then on every voice of an annotation must be in it.

## 1. `characters.json`

```json
{
  "narrator": "Ilse",
  "characters": [
    {"name": "Ilse", "aliases": ["the girl"], "main": true,
     "voices": [{"voice": "Ilse (child)", "from": "vol01", "to": "vol03"},
                {"voice": "Ilse", "from": "vol04"}]},
    {"name": "Brann", "gender": "m", "voices": "Brann"},
    {"name": "Gate guard", "voices": "Gate guard"}
  ]
}
```

- `characters` (required): one object per character.
  - `name` (required): the name the annotation gives in its `voice` field.
  - `aliases`: other names the text uses for the character.
  - `main`: `true` for a main character (their voices must be approved, section 2).
  - `gender`: `m`, `f` or `any`, optional. Used only by the attribution checks of
    `fullcast check` (see [checks](checks.md)); it wins over the gender learned from the
    dialogue tags, and `any` keeps a character in disguise out of the gender checks.
  - `voices` (required): one voice name for every volume, or a list of ranges when the
    character ages or changes. `from` and `to` are inclusive volume names; either may be left
    out for an open range. Ranges must not overlap. A volume outside every range has no voice
    for that character, which `cast check` reports.
- `narrator`: the character who tells the book in the first person, if that teller is also a
  character of the story; left out otherwise. What it changes, and what happens without it:
  [annotation guide](annotation-guide.md), section 1.

Names are unique; an alias may be shared by several characters (a family name used by
relatives), but never twice on one character nor equal to a character's name; `narrator` is
reserved. An annotation's
`voice` is `narrator` (the narration voice, the voice named `narrator` in `cast.json`) or a
character `name`. Unknown keys are errors, with a suggestion when one is close.

## 2. `cast.json`

```json
{
  "voices": {
    "narrator": {
      "refs": {"calm": "voices/narrator/calm.wav", "tension": "voices/narrator/tense.wav"},
      "approved": true
    },
    "Ilse": {
      "refs": {
        "calm": "voices/ilse/calm.wav",
        "anger": "voices/ilse/anger.wav",
        "dry reproach": "voices/ilse/dry.wav",
        "grave": "voices/ilse/grave.wav",
        "register:shout": "voices/ilse/shout.wav"
      },
      "fallbacks": {"tension": "anger"},
      "lora": "loras/ilse",
      "approved": true
    },
    "Gate guard": {"refs": {"calm": "voices/guard/calm.wav"}, "timbre_only": true},
    "Ferryman": {"same_as": "Gate guard"}
  },
  "volumes": {
    "vol05": {
      "Ilse": {"refs": {"anger": "voices/ilse/anger-hoarse.wav"}, "approved": true}
    }
  }
}
```

A voice has:

- `refs`: key -> reference recording, a path relative to the project: parts separated by
  `/`, none empty, `.` or `..`, none starting with `~` or holding `:`. Write the letter case of
  the file on disk exactly: `cast check` reports a difference even where the disk ignores case.
  Or `bank:<sound>`, a recording of the voice bank, read there ([formats](formats.md), section 17):
  written by `fullcast bank use`, not by hand.
  A key is a family (`calm`, `anger`...), a nuance (`dry reproach`), a free name that a line
  can force with `ref=` (`grave`), or `register:<register>` (`register:shout`,
  `register:whisper`...).
- the transcript of each reference: the `.txt` file next to it (`voices/ilse/calm.txt`), the
  exact words spoken. Missing or empty, `cast check` reports it, except for `timbre_only`.
- `fallbacks`: key -> key of this voice, written by a person who listened and decided
  (`"tension": "anger"`). The target must be one of the voice's `refs`. A fallback written for
  one voice never applies to another.
- `lora`: the LoRA adapter of the voice: a folder holding `lora_config.json` and the
  weights, as the engine loads it (a single weights file is not accepted). Relative to the
  project (same rules as `refs`) or absolute on this machine; an absolute path of another
  kind of system (`/data/lora` on Windows, `C:/lora` elsewhere) is refused. `cast check`
  reports a missing folder, a single file, or a folder without `lora_config.json`.
- `timbre_only`: the voice copies the timbre of its references without their transcripts
  (for a character whose recordings are in a language the model cannot transcribe).
  Without a transcript, the engine takes a group in brackets at the very start of the text
  as a style instruction: it obeys it and never says it. So for these voices only, a line
  that opens with a parenthesis (after any quote, dash or space; ASCII or full-width
  brackets) is sent without its brackets, every word kept: `(It snowed.) We left.` is sent
  `It snowed. We left.`, and `(Quietly) over here.` is sent `Quietly, over here.` (a comma
  for the pause of the bracket). Voices with transcripts read such a group aloud and get
  the line as written. The tool never sends a style instruction.
- `approved`: `true` once you have listened to the voice and accept it. Required for the
  `narrator` voice and for the voices of `main` characters and of the narrating character;
  not for minor characters. Write it with `fullcast cast approve` (section 6), which adds
  `approval`: the date and a digest of what you approved.
- `approval`: written by `fullcast cast approve`, only next to `"approved": true`: `date`
  (`YYYY-MM-DD`), `refs` (key -> digest of the reference's audio, transcript and timbre-only
  flag) and `lora` (digest of the LoRA, or null). When what the voice plays no longer matches
  it (a reference changed, its transcript, its LoRA, a key added or removed), the voice is
  unapproved and `cast check` names the keys that changed. An `"approved": true` written
  by hand, without `approval`, holds as before, unchecked.
- `same_as`: borrow another voice entirely (a minor character with few lines). The entry may
  only add `approved`, its own: the lender's approval was given for another character. The
  voice borrowed must not itself borrow.

`volumes` holds exceptions for one volume, with the same shape as `voices`: `refs` and
`fallbacks` are merged key by key over the shared voice, the other fields replace it, and a
voice may exist only in a volume. A `same_as` in a volume's block makes the voice a borrowed
one in that volume. An approval holds in a volume only if it is written in the same part
(shared or the volume's block) as the last change of the recordings the voice finally plays,
its own or its lender's. So a block that changes `refs`, `lora`, `timbre_only` or `same_as`
of a voice must also approve that voice, and every voice borrowing it, with
`"approved": true` in the block; otherwise they are unapproved in that volume (an `approval`
need when the voice requires one). A block that changes only `fallbacks` keeps the shared
approvals. Volumes are matched by
number: `vol5` and `vol05` name one volume, and two blocks for one volume are refused (as are
`[engine.volumes]` blocks of `project.toml`, matched by number too). Exceptions apply to that volume only; there are no copies of
the cast per volume. A reference may be changed in place, under the same file name: takes
are keyed by the content of the reference and its transcript, so lines made with the old
one are made again. The change cancels the voice's approval only when `fullcast cast
approve` recorded it (section 6): a file replaced by hand under an approval written by hand
(`"approved": true` alone) stays approved, unseen; `cast check` lists such approvals.
`fullcast cast add` withdraws every approval of what it changes, recorded or not.

## 3. `nuances.tsv`

```
# nuance	key
quiet grief	grave
dry teasing	dry reproach
```

One `nuance<TAB>key` per line; `#` lines and blank lines are skipped. When a line's nuance is
not itself a reference key of its voice, the key given here is tried before the family. It
applies to every voice that has that key.

## 4. How a reference is chosen

For each line read aloud (not `silent`, `break` or `ignore`):

1. the voice: `narrator`, or the voice of the character for this volume (`characters.json`),
   then its entry in `cast.json` (a borrowed voice gives its lender);
2. a forced `ref=`: used if the voice has it, otherwise an error, never ignored;
3. `register:<register>` (a line without a register is `narration` or `dialogue`);
4. the exact nuance;
5. the nuance translated by `nuances.tsv`;
6. the family;
7. the fallbacks written for this voice, for the same keys in the same order.

Nothing else: no neighbouring emotion, no `calm` by default, no narrator in place of an
unknown voice. When nothing matches, the error names the voice and the emotion and lists the
usual neighbours as advice (for `fear`: `worry`, `tension`, `surprise`, `sadness`, `calm`);
you decide, then add a reference or write the fallback. `cast check` prints how many lines
of the volume use a written fallback, per voice.

## 5. `fullcast cast check <vol> [--similar]` and `fullcast cast show [voice]`

`cast check` lists what volume `<vol>` still needs, grouped by kind, voice and key, with the
number of lines and a few example segments (`07/0003`). Exit code 1 if anything is missing.

| Kind | Meaning |
|---|---|
| `voice` | the line's voice has no voice in this volume, or that voice is not in `cast.json`. For a voice not in `cast.json` yet, one need per key its lines will read (their forced `ref=`, else their emotion family), with the number of lines: the recordings to bring before its first `cast add` |
| `ref` | a forced `ref=` that the voice does not have |
| `family` | no reference for the emotion and no fallback written |
| `ref_file` | the reference recording does not exist |
| `transcript` | the `.txt` next to a reference is missing or empty |
| `lora` | the LoRA folder of the voice is missing, is a single file, or has no `lora_config.json` |
| `approval` | a voice that must be approved is not, or the owner refused the voice, main or minor, in the page (the hint gives the date and the id of the remark that `fullcast remarks done` closes) |
| `decision` | a line with no voice or no family |

Only references that the volume's lines actually use are checked for files and transcripts.
A file whose letter case differs from the path written is a `ref_file` or `transcript` need
with a hint. Approval is listed for every line of a voice that needs it, even a line that also
fails for another reason. Malformed files (unknown keys, bad paths, a fallback to a missing
key, a borrowing chain) are errors before any check; `cast check` checks the blocks of every
volume, not only the one asked, and warns about a block for a volume that has no text or
annotations folder (a typo in the volume name).

Voice and character names and reference file names are story information. Past
`read_up_to`, `cast check` prints counts only and writes the names and examples to
`build/private/`. `cast show` prints a voice only when no `read_up_to` is set, when it is
the `narrator`, or when it reads a line in a volume you have read; the others are counted.
`cast show --volume <vol>` includes that volume's exceptions, and hides everything for a
volume past `read_up_to`.

`cast check` also reports on the reference recordings the volume's lines read (with their
own key or through a fallback), from what `fullcast cast add` measured (section 6). A
reference that no line of the volume reads (the `calm` of a voice whose lines here are all
angry) is not looked at: its warnings stay in its `<name>.check.json` and in what `cast add`
printed, and `fullcast audition` is where it is heard. For the references read: a reference
never measured, or changed since, is a
warning (references made before, or by hand, are all "never measured": listen to them;
measuring one means making it again with `cast add`, which makes its lines again); the
errors and warnings found when it was made are repeated; a transcript changed since its
add (edited by hand) is a warning, `transcript_changed_since_add`: it is no longer checked
against the audio, and the warning gives the command that verifies it again (`cast add`
of the reference itself, `--as-is` at its own path with `--text-file` its own `.txt`, run
from the project folder; a new reference, to hear and approve again). An editor's final
newline or byte order mark is no change. References added before the transcript was
recorded (no `"transcript"` in their record) raise no such warning. A transcript that does
not end on a sentence end (of the project's language) is an error, since the model continues
the end of its reference at the start of every take. Errors make the exit code 1.

`fullcast cast check <vol> --similar` also warns of the voices a listener may take for one
another. It compares the voices that read the lines of the volume's annotations (with the
volume's exceptions; a voice that is `same_as` another is that voice), not the rest of
`cast.json`. Voices with exactly the same reference files, such as extras read from one
recording, are one voice here: compared once, under all their names, never with each other, and
the summary line counts them. The centre of a voice is the mean of the speaker embeddings of its
references, as in the check of the takes, and two voices whose centres have a cosine similarity
over `[engine] similar_voices` are listed, closest first. The default, 0.7, is provisional: it
was set from one real cast, where the pairs of different recordings were 644 over 0.4, 33 over
0.7 and 10 over 0.8. The list is one of candidates to listen to, closest first: raise the limit
if it names voices you tell apart, lower it to hear more. Under each pair, every reference of
both sides has its similarity to the two centres; one `nearer` the other voice is the first to
replace. These are warnings: the exit code does not change. The option needs the engine and waits for the GPU; without it `cast check` never starts the worker. A pair with a voice
that `cast show` would hide is only counted, its names written to `build/private/`.

## 6. Making references and hearing the voices

### `fullcast cast add <voice> <key> <audio> [--from S] [--to S] [--as-is] [--volume V] [--file F] [--text T | --text-file F]`

Makes the reference `key` of `voice` from a recording (any format the engine reads: WAV, FLAC, OGG, MP3) and writes it in `cast.json` (the shared part, or the block of `--volume`;
a new voice is created). It needs the engine (Whisper and the speaker embeddings run
in the worker) and waits for the GPU like any other job.

1. The window `--from`-`--to` (seconds; the whole file by default) is read as one channel and
   transcribed, with word times.
2. A cut point is a sentence end (the project language's own rules) followed by at least
   0.12 s before the next word, the sound from 0.03 to 0.15 s after the word staying under
   -35 dB. A start is the first word after such a point, or the window's first word when it
   does not start lowercase and the window opens on 0.12 s of sound under -35 dB (a window
   with a cut point but no such start is refused, `no_start`: move `--from` into a pause
   before a sentence). That start
   is a level test, Whisper's word times being unreliable there: it cannot tell a pause from
   the closure of a doubled consonant (100 to 200 ms of silence inside a word), so listen to
   the start of every reference.
3. Without `--from`/`--to` the tool proposes the window itself: of the runs of whole
   sentences between two such points that last at most 20 s, the one nearest above 8 s
   (about 8 s is wanted; earliest on a tie), else the longest one; when every run is
   longer than 20 s, the shortest. With them, the longest run inside the window. The cut falls 0.10 s after the last word (or half way
   to the next one), with a 40 ms fade out; a start after a pause falls half way into it (at
   most 0.15 s before the word) and gets a 15 ms fade in.
4. The cut file is transcribed again: Whisper's text of it is its transcript (`.txt` next
   to it), so the text always matches the audio. Its checks are stored next to it
   (`<name>.check.json`, with the file's hash, and the transcript's: where it came from,
   and its digest as the engine reads it, so that `cast check` sees an edit).
5. `--as-is` keeps the file whole: it is refused unless its last 20 ms are under -35 dB (a
   reference cut in the middle of a word is refused) and it ends on a sentence (below). It still
   writes a new file (one channel, float WAV) and a new transcript: a reference that existed
   before is then a new reference, and every line made with it is made again.

**A transcript you know** (a corpus that ships its sentences, a text you had read aloud):
give it with `--text "..."` or `--text-file F` (UTF-8). Whisper's text is then not written;
yours is checked against what is heard, the same comparison as for a take, with its
threshold (0.9, `src/fullcast/quality/text_check.py`):

- It must end on a sentence end of the project's language, its own final punctuation
  (refused before any work otherwise, `text_no_sentence_end`).
- The text is the window's: the window (`--from`/`--to`, or the whole file with `--as-is`)
  is cut on silence alone, from its first word to its last, one cut only. A text that does
  not match the words heard in the cut is refused (`text_mismatch`), with both texts in the
  details: correct the text, or the window so that it holds this text and only it. Whisper
  mishearing words (two of four letters or more) refuses a right text too: give a window
  where it is heard well, or another recording.
- A text that matches is written as given, its spelling and punctuation yours (its line
  breaks and runs of spaces made single spaces: a file of one sentence per line is one
  transcript); the record
  says it was given and verified (`"transcript": {"source": "given", "verified_score": ...}`),
  not heard.
- A `.txt` of the same name next to the recording is never taken silently: the add, run
  without a text, writes Whisper's and says that the file is there and how to give it.
- Not for a timbre-only voice (no transcript).

**Whether a reference ends on a sentence** is decided from the audio and the words, never
from a punctuation mark of Whisper's alone: Whisper may write a clean clip with no
punctuation and no capital at all. The end must be a word that ends in a real silence (the
engine continues the end of its reference, so it must not end on a sound): the last 20 ms
under -35 dB, not more than 25 dB above the room tone (table below), and, for a cut made by
the tool, the last word heard in the cut file the one chosen. Then:

- When a sentence end is written at the end (by Whisper, or in the text given with
  `--text`, its own final punctuation), that is the end: a cut point as in step 2, or, for
  `--as-is`, the silent last 20 ms.
- When none is written, the silence decides alone and must be longer. For `--as-is`: the
  last 0.30 s of the file, every 20 ms frame under -35 dB (measured on the levels, not on
  Whisper's word times, which end early). In a window searched: 0.30 s at least from the end
  of the word to the next word (Whisper's times), and the mean level from 0.03 to 0.30 s
  after the word under -35 dB. A pause inside a sentence often lasts 0.12 to 0.25 s:
  0.30 s is a choice, not a measure on a corpus, so such a reference gets the warning
  `end_unmarked`; listen to its end. A window in which Whisper wrote no sentence end at all
  is searched on its pauses of 0.30 s alone (no capital needed at the start). The
  transcript written then ends on the language's full stop, added after Whisper's text (a
  trailing comma, semicolon or colon dropped): the engine reads the transcript before each
  line.
- A first word in lowercase refuses an `--as-is` file only when Whisper wrote its
  punctuation (its case then means something); otherwise it is a warning.

The reference is written as `voices/<voice>/<key>.wav`, or `voices/<voice>/volNN/<key>.wav`
for a `--volume` one (the voice and the key in the path are made plain: lower-case ASCII
letters without accents, dashes for spaces, so `Old Marta` gives `voices/old-marta/`) (`--file`, relative to the project, to choose): a reference for a
volume never replaces a file another part plays. A file that is already the reference of
another voice, key or volume is refused (two voice names may give one file name). Every
approval of every part that plays the file written is withdrawn, recorded or written by
hand: the voice's and those of the voices borrowing it (`same_as`); a block that overrides
the key, or makes the voice borrow another one, keeps its approval.

`cast add` is all or nothing, and an approval never stays over a recording nobody heard.
`cast.json` is checked before any work; the new files are staged next to their targets
(`<name>.part`), `cast.json` changed, then the old files moved aside (`<name>.old`) and the new
ones put in place. A refusal, or a failure at any of these steps, leaves the project as it
was: the old files are moved back, and `cast.json` put back once every file is back. When a
file cannot be put back (held open by another program, say), the error `not_restored` lists
each thing that is not as before with the way back: a new file in the place of an old one
kept as `<name>.old` (rename the copy over it), an old file missing and kept as `<name>.old`
(rename it back), a new file that could not be removed where there was none (it has no
copy: remove it), or `cast.json` itself when it alone could not be put back (its earlier
text is not kept as a file). In all these cases `cast.json` keeps the change: it names the
new reference and the approvals of every voice that plays it stay withdrawn; if the key
played another file before, or did not exist, the error says so and going back means
writing that in `cast.json` by hand. To go on instead, remove the copies, if any, and run the
command again. Either way, listen to the voice and approve it again. A command killed in
the middle leaves the same state without the message.

Once every file is in place the add has succeeded: an old copy that cannot be removed is
only noted. A copy kept aside is never overwritten: while a `<name>.old` of one of its three
files exists, its file in place or not, `cast add` refuses to write that reference before any
work. The tool cannot tell the two cases apart, you can: remove the copy if the add that left
it said the reference was written; put it back in place of its file if that add failed or was
interrupted. A leftover `.part` of the files to write is removed at the start. A window refused by the checks,
proposed or inside `--from`/`--to`, is followed by the next candidate that ends elsewhere
(four candidates at most). A window with a negative start, an end not
after its start, or an end beyond the recording is refused. Past `read_up_to` (with
`--volume`), the file and the words heard are written to `build/private/` only. The output
ends with what the checks cannot see: listen to the end of every reference.
Levels are measured on the audio brought to the engine's loudness (-22 LUFS),
so the dB values do not depend on how loud the recording was made.

Each finding carries the code that `cast add` and `cast add-many` print, and that
`<name>.check.json` keeps (`cast check` repeats them, section 5):

| Check | Refused (code) | Warning (code) |
|---|---|---|
| length | under 5 s (`too_short`) | under 8 s (`short`), or over 20 s (`long`) |
| no word heard | `nothing_heard` | |
| no cut point, a start in the middle of a sentence | `no_end`, `no_start`, `starts_mid_sentence` (an `--as-is` file whose punctuation Whisper wrote); `no_more_candidates` once four windows were refused | |
| end of the file (last 20 ms) | above -35 dB, cut on a sound (`loud_end`) | above -45 dB (`end_not_silent`) |
| end of the file against the room tone (10th percentile of its pauses) | more than 25 dB above it and above -45 dB: a word cut short, even on a quiet consonant Whisper still writes whole (`end_above_room_tone`) | the room tone cannot be measured, less than 0.2 s of pauses (`room_tone_unknown`) |
| end of the file on digital silence | | the end is judged where the sound stops (`digital_silence_end`) |
| a sentence end written at the end | in a text given (`--text`): no, refused (`no_sentence_end`; `text_no_sentence_end` before any work) | Whisper's text: no, the end judged on 0.30 s of silence (`end_unmarked`) |
| a text given matches the words heard | no: refused (`text_mismatch`) | |
| last word heard in the cut file is the last word chosen | no: refused, the cut took part of it (`last_word_changed`) | |
| first word lowercase | | `starts_mid_sentence` |
| the two halves' speaker embeddings | | cosine distance over 0.60 (`two_voices`) |

What the checks cannot see: a second voice that speaks only briefly, or that speaks in both
halves; music or noise under the voice (only the pause after the cut is measured); echo
beyond that pause; a word cut where the sound is already down to the room tone; an
emotion that does not come through. The halves distance is a warning, not a refusal: on 40
references of a real cast, the halves of one reference measured over 0.60 once (39 of 40
under it), and halves of two different voices measured under 0.60 in 5 pairs of 40. Listen
to every reference (`fullcast audition`).

The end against the room tone was set on the real try: cuts 30 and 60 ms before the end of a
sentence's last word ended at -38 and -43 dB, 55 to 59 dB above the room tone, while Whisper
still wrote the word and its full stop. Measured as `cast add --as-is` measures, on 297
references of an older cast: 50 end above -35 dB; of the 46 ending between -45 and -35 dB, 32
are refused by the room-tone rule and 14 kept (their pauses are noisy, so the end is near
the room tone); the 9 that the older tool's control listed as ending on a sound are all
refused. A refused end tells you to end at an earlier sentence (`--to`) or to take another
recording.

Two paths of `cast.json` that name one file (`voices/ilse/calm.wav` and
`voices/Ilse/calm.wav` on a disk that folds case) are one reference: `cast add` and its
approvals treat them as one, and `cast check <vol>` reports them among the voices of the
volume's lines, in the shared part and the volume's block (`two_spellings`).

A timbre-only voice is cut on silence alone (no sentence rule, no transcript written).

### `fullcast cast add-many <table> [--volume V]`

Adds several references in one session of the worker: each `cast add` starts the engine
worker (12 to 21 s on the machine of a trial that made 45 of them), this starts it once.
The table is a UTF-8 text file, tab-separated, with a header row naming its columns; blank
lines and lines starting with `#` are skipped:

```text
voice	key	recording	as_is	text_file
narrator	calm	narrator/calm.flac	yes	narrator/calm.txt
Ilse	anger	ilse/take-03.wav
```

`voice`, `key` and `recording` are needed; `from`, `to` (seconds), `as_is` (yes or no),
`file`, and `text` or `text_file` are the options of `cast add`, row by row. The table may
be anywhere (the work's `voices/` folder keeps it with the references, out of git). Paths
are relative to the table's folder, or absolute (`file`: relative to the project, as
`--file`); `--volume` applies to every row. `as_is` is the first choice for recordings
already cut to one passage that ends on a silence (corpus clips, sentences read one by one):
kept whole, their ends checked; leave it out for long recordings, where the tool proposes a
window. The table is refused whole, before any work, when a row cannot be read or when
two rows write one reference (a voice and key, or a file).

Each row is checked and written as a single `cast add` writes it, with the same guarantees:
a refusal of one row (its checks, a missing recording, a text that does not match) is kept
as its result and the next row goes on. A row whose add could not be undone
(`not_restored`), a stop asked in `build/control.json`, or a worker that failed ends the
command there, after a summary of the rows done (`stopped after N row(s) of M: ...`; with a
reference made of parts in the table, `reference(s)`, each counted once); a
command killed in the middle leaves every row before it written and the row
it was on as a single killed `cast add` leaves it. The summary lists each reference, written
(its file, length, where its transcript came from, its warnings) or refused (its line in the
table and the reason); exit code 1 when a reference was refused. Past `read_up_to` (with
`--volume`), the rows go to `build/private/`, the screen keeps the counts.

`timbre_only` (`yes` or `no`) on a row: with `yes`, a voice that has no reference yet (absent
from `cast.json`, or without `refs`) becomes timbre-only with this reference; a voice that
already has references with a transcript is refused (`timbre_only_mismatch`: decide first what
becomes of them). A `timbre_only` row carries no text.

#### References made of parts

Rows that share a `voice` and a `key`, each with a `part` (a whole number from 1), make one
reference of several clips joined by silences. Per part: `recording`, `from`, `to`, `text` or
`text_file`, and `gap` (the seconds of silence before the next part; none on the last part;
0.05 to 1.00 s); per reference: `file` and `timbre_only`, written the same on every row or on
the first only. Numbers from 1 to N without a gap or a double, values per reference that
agree, no `as_is` on a part: otherwise the table is refused whole (`table`). A single row with
`part = 1` is a reference of one part.

```text
voice	key	recording	from	to	part	gap	text_file
Ilse	calm	clips/a.flac			1	0.35	clips/a.txt
Ilse	calm	clips/b.flac	30	34	2	0.12
Ilse	calm	clips/c.flac			3		clips/c.txt
```

The parts keep their order: **the last part gives the tone** (the engine continues the end of
its reference). A part is not a window of `cast add`: no five seconds, no sentence start, no
full stop asked of its text. Its window (the file, or `from`-`to`) is cut on the words heard in
it, first to last: at most 0.15 s before the first word with a 15 ms fade, 0.10 s after the
last (or half way to the next word) with a 40 ms fade. The cut part is transcribed again: its
words are its text, or the text given is compared with them. Only the last part ends as a
reference ends: every end check of `cast add` (real silence after its last word, its end
against the room tone, its last word unchanged when no text is given, a sentence end in a text
given, before any work). The parts are then joined with their gaps, and the joined file is
judged on its length. Its transcript is the parts' texts in order: after a gap of at least
0.20 s a text without a sentence end gets a full stop; under it, the sentence goes on.

| Check | Refused (code) | Warning (code) |
|---|---|---|
| a part's words, first to last | under 0.8 s (`part_too_short`); no word heard (`part_nothing_heard`) | |
| a part's edges | | less than 0.05 s under -35 dB before its first word or after its last (`part_tight_edge`) |
| a text given for a part | matches the words heard under 0.9 (`part_text_mismatch`) | |
| the last part | the end checks of `cast add` (`no_end`, `loud_end`, `end_above_room_tone`, `nothing_heard`, `last_word_changed`; `text_no_sentence_end` before any work) | `end_not_silent`, `digital_silence_end`, `room_tone_unknown`, `end_unmarked` |
| the joined file | under 5 s (`too_short`) | `short`, `long` |
| each part's speaker embedding against the centre of the others | | distance over 0.60 (`part_other_voice`, with the part's rank) |

A part refused refuses the reference: the summary names the part by its rank and its line in
the table, nothing of the reference is written, and the next reference goes on. The writing is
the one of `cast add`: all or nothing, copies kept aside, approvals withdrawn. A timbre-only
voice has no text: each part is cut on silence alone. `<name>.check.json` keeps, besides the
checks of the joined file, its `destination` (the `--volume` given, or `null`; a simple
reference gets it too) and its `parts`: rank, line, the digest of the recording, the window
in seconds of the recording, the gap, where its text came from (`given`, `heard` or `none`)
and its digest, and its warnings, which `cast check` repeats with the part's rank. The
thresholds of this section are the keys of `[reference]` in `media/media.toml`, provisional
until a real try confirms them ([media](media.md#provisional-values)); a `media/media.toml`
that cannot be read stops a table with parts before any work, never a table of simple
references.

#### References cut from a media item

A clip of a media item ([media](media.md)) only goes into a reference whose destination admits
its media item: with `--volume V`, a media item that is readable or tied to a volume up to V; without
it (the shared part, played by every volume), a readable media item only. A media item tied to no
volume, in a source that tells the book, is admitted nowhere; a source declared `story = "other"`
is admitted everywhere. `cast add` and `cast add-many` know a clip by its path (under
`build/media/sources/<source>/<code>/`) or, wherever it lies, by its content: a file whose size
is the `bytes` of a clip of a `clips.tsv` is hashed and compared with its `sha256`; any other
file is never hashed. `media/media.toml` is read only when a recording is known as a clip: a
reference made of ordinary recordings never opens it, and when it cannot be read for a clip,
its error is shown and nothing is written.

What this recognition does not cover, where the owner keeps the rule by hand: a clip encoded
again (another format, another level) has other bytes and is no longer known. A copy of a
media item's voice track, mix or rest (`voice.flac`, `mix.flac`, `rest.flac`) is known by its path
only while it stays under `build/media/sources/<source>/<code>/`; copied out of it, it is an
ordinary recording. The media item's own video file, given to `cast add` with `--from` and `--to`,
is never known as a media item.

A clip of a media item the destination does not admit refuses the reference before any work
(`media_item_past_volume`): the message names the part by its rank and its table line, never the
media item, its volume, a name or a text; nothing is written and nothing is removed. A table edited
by hand after `fullcast scout table` therefore cannot bring such a clip in. `<name>.check.json`
keeps the media item of each clip (`"media_item": {"source", "code"}`, in each part, or at the top of a
simple reference).

Without `--volume`, `cast add-many` refuses before any work, in one fixed line that names no
voice, a table meant for a volume past `read_up_to`. A voice is **showable** when the
annotations of a volume read name it (the narrator and the voices they borrow included), in
`cast.json` or not yet; the same rule decides whether a proposal without a volume is hidden. The
refusal comes for the table of a proposal of the store (`prop-NNNN.tsv`, written by
`fullcast scout table`) made for a volume past `read_up_to`, or for no volume and a voice that
is not showable; and for a row whose voice is not showable and is known only by a volume past
`read_up_to` (its block of `cast.json`, or its annotations). A proposal of the store, or an
annotation of a volume past `read_up_to`, that cannot be read refuses in doubt, by the same
line. A proposal made for a volume read stays hidden when its voice is not showable: without
`--volume` it is refused; with it, the summary of `add-many` is written privately, as for a
volume not read. Run it again with `--volume <vol>`.
A character of a volume read who comes back later goes to the shared part, as a person keeps
one voice; a voice new to every volume is not judged; nothing changes without `read_up_to`, and
nothing past it is read when no volume past it exists.

Afterwards, `cast check` (and `fullcast check`, the page and the `check` step of
`fullcast produce`, which read the same findings) judges these media items again with today's
boundary and gives the **warning** `reference_past_volume` in two cases only: a part whose
media item is no longer admitted for the reference's destination (`read_up_to` moved back, or the
media item was tied to a later volume with `fullcast media assign`), and a reference made for the
block of a volume not read yet that another volume plays. It says nothing of a shared voice made
on readable media items, which plays in every volume. A warning changes no exit code and stops
nothing; the remedy is a new reference (`cast check` never mends nor removes one).

### `fullcast audition <vol> [--all] [--voices A,B] [--fallbacks] [--out DIR]`

Writes one folder per voice the volume needs (default `build/audition/<vol>/`), holding for
each reference key of the voice:

- `<key>.reference.wav`: the reference as the engine hears it (one channel, loudness evened
  out to -22 LUFS, peaks above 0.8 rounded by a soft limiter, 0.4 s of silence after it),
  or the original file when the worker has not prepared it, which `listen.txt` says;
- `<key>.example.wav`: one real line of the volume read with it. Of the voice's lines with
  that reference, the first is skipped and the one of middle length among the others is
  taken (a speech tag read behind its carrier only when there is nothing else).

Every reference gets an example, also one that no line of the volume reads with (no line of
its emotion, none sent to it by a fallback, or its lines all shouted and read with
`register:shout`): it then reads one of the voice's real lines, annotated with another
emotion or register: the line that a fallback written in `cast.json` would send to it
first, else the longest of 3 words or more that fits in one take. `listen.txt` says so under
the file, with the line's own annotation, for example `no line of Lina reads with calm in
this volume: this example is a line annotated joy, read with this reference; chosen as the
longest line of this voice within one take, of 3 words or more`. This is an audition
example only: lines of an emotion without a reference are still listed as missing, and
`fullcast check` and `fullcast generate` still refuse them until a reference or a fallback
is written.

**Fallbacks.** A line read through a fallback written in `cast.json` reads with the
reference the fallback names, among that reference's own lines: by default the example of
that reference may be one of its own lines, and the lines the fallback sends there are then
first heard in the finished book (`listen.txt` marks such a reference `(a fallback written in
cast.json)`). `--fallbacks` gives each reference its example from its own lines (when it has
some), and each fallback the voice's lines use one example more, a line it sends there:
`<key>.fallback-<from>.example.wav` (`ref-NN.fallback-NN.example.wav` past `read_up_to`),
listed as `calm, through the fallback written in cast.json for joy`. Off by default, since
each is one take more for the audition; that take is one of the volume's, like every example
read with its own reference, so generating the volume reuses it and the book costs no more.

One file per reference and per example: never one long file with announcements. The
examples read with the reference their line uses are the volume's own takes, made like
`fullcast generate` makes them and kept in the take cache: generating the volume later
reuses them. The whole audition runs in one worker session.

By default only the voices not approved yet are heard; `--all` hears every voice of the
volume, `--voices` the ones named. Lines that cannot be cast (no reference for an emotion,
a missing file) are left out and listed with what to do: add a reference
(`fullcast cast add`) or write a fallback in `cast.json`. The tool never picks a fallback.
`listen.txt` in the folder lists each file, the line read, how many lines use each
reference, the examples kept under the quality threshold (a poor take says little about the
voice: hear it knowing that), and ends with the `fullcast cast approve` commands; the same is
printed. Exit code 1 when an example could not be made.

Past `read_up_to`, folder and file names are anonymous (`voice-01/ref-01.example.wav`),
nothing about the lines is printed, and the list, the names and the approve commands are in
`build/private/audition-<vol>.json`.

### `fullcast cast approve <voice> [--volume V] [--audition V]`

Writes `"approved": true` and its `approval` record (the date and a digest of every
reference and of the LoRA) for the voice: in the shared part, or in the block of `--volume`.
A volume's block that changes the voice's recordings needs its own approval (section 2):
`cast approve` without `--volume` names those volumes, the ones you have read by name and
those past `read_up_to` as a count only (the local page says them the same way). Approving is never refused, but it
says which references were not heard in their current content (no audition made, or the
reference changed since). `--audition V` reads an anonymous name (`voice-03`) from the
audition of volume `V`, so a voice past `read_up_to` can be approved without its name being
shown, and approves what that audition let you hear: in the block of `V` when that block
changes the recordings of the voice (or holds its approval), otherwise in the shared part,
the same place as the command of the audition's listing. `--volume` still chooses the
place when given. It does not close the remark of a voice the owner refused: `fullcast remarks
done` does.

### The voice bank

A voice made in one work can serve another. No recording is held twice: `fullcast bank add <voice>`
moves its references into the bank, and the work reads them there; `fullcast bank use <entry> <voice>`
writes the same references (`bank:<sound>`) in another work's `cast.json`, not approved, and copies
nothing. Moving changes neither the approvals nor the takes, but the bank does not keep the media item a
recording was cut from: `cast check` can then no longer judge it against the reading boundary.

The use is refused for a voice that has references already, its own or borrowed, here or, without
`--volume`, in a volume's block (`voice_has_references`). An entry in another language than the work
makes the voice `timbre_only`. Fallbacks are not carried over: they were chosen for another character.

A work whose voices read the bank needs it. `cast check` says when it is not there. `fullcast bank detach
<voice>` (or `--all`) copies the recordings back into the work: run it before moving the work to another
machine. The commands and the files: [formats](formats.md), section 17.

## 7. Training a LoRA

### `fullcast cast train <voice> [--dataset D]`

Trains a LoRA of the voice on its training set (`fullcast scout dataset`, see
[media](media.md), "Training set"): `voices/<voice>/lora/dataset/` by default, or the
`dataset/` folder `--dataset` names, relative to the project (a set made for a volume:
`voices/<voice>/volNN/lora/dataset/`). A set whose clips are missing or changed since it was
made is refused before anything starts: make it again. The run is written in `run-NNN/`, next
to the set's folder (its path is in the summary), and the last line names the comparison to
run next.

The command first says the estimated time of the steps left (`[lora] seconds_per_step`, about
13 s a step on the card the old project measured: hours), then trains through the tool's lock
of the card and its guard, like any GPU work: the synthesis engine is stopped first, and the
card serves one job at a time. A run's steps come from the size of the set (`[lora] passes`
over its training part, rounded to `steps_rounding`, between `min_steps` and `max_steps`).
Progress is noted every `[lora] slice_steps` steps: `run.json` and one `lora_train` event of
the page's journal. At the end, at a stop as at a failure, it says the step reached, the
points kept and **the number of resumes**; a state rebuilt from a kept point and a return to
step 0 each have their own line, made of numbers. Only counts, setting names and paths are
said: nothing of the set's clips, and the text of a failed step stays in the error's
details.

**Stopping and resuming.** The training is one launch of the official code that goes to its
end; it is only interrupted when it must be. A pause, a stop or a game taking the card lets
the step in progress finish and the state be written (`[lora] stop_seconds`, a minute and a
half by default, then the trainer is killed); the training resumes from that state, by itself
after a pause or a game, and when you run `fullcast cast train` again after a stop.

What is lost, exactly: nothing but the step in progress when the stop has time to finish. In
any other case, Ctrl-C and a closed session among them (the trainer then has only fifteen
seconds), at worst the work since the last periodic save, at most `save_every` steps. Never a
kept point.

**When a run is resumed, and when a new one opens.** The command resumes the last unfinished
run (`running`, `paused` or `failed`) made of the same set (its digest) and the same training
settings: `rank`, `alpha`, `learning_rate`, `steps`, `batch`, `accumulation`, `save_every`,
`warmup`. Otherwise it opens a new run and leaves the other one as it is; when an unfinished
run exists, it says what differs (`dataset changed`, or the setting with its two values).
Changing `keep`, `stop_seconds` or `workers` opens no new run: they are read again at each
launch. An engine made again with another base model cannot resume a run: that run becomes
`stale`, nothing of it is removed, and the command says so and opens a new run in the same
launch. A `stale` run is never resumed.

**The bias of a resume.** The order of the batches starts again from the beginning at each
launch: a run often interrupted is not quite worth a run made in one go. That is why the
command, and the comparison of the points kept, show the number of resumes: a run you mean to
keep is best trained while the card is free.

An engine without the training code makes the command say so and stop with nothing written.

The `[lora]` settings (see [media](media.md), "Provisional values") were not measured on this
tool: the first real trainings confirm or replace them; the learning rate in particular has
no measure behind it.

### Comparing with and without a LoRA

`fullcast cast compare-lora <voice> <vol> [--run P] [--lines N]` reads the same lines of the
volume without the voice's LoRA (`base`) and with each point kept of a run (`step-NNNNNNN`):
the last finished run of the voice (the volume's set first, then the shared one), or the
`run-NNN/` folder `--run` names. The lines are `--lines` lines of the voice (`[lora]
compare_lines` by default), spread evenly through the volume; each is read with two seeds,
the first two of the volume's `[engine] seeds`.

**What is compared.** Takes made for the comparison only: one seed each and no fallback seed,
in a folder of their own, `build/lora-compare/<hash>/`, whose name holds neither the voice nor
the text. They never enter the book's take cache (`build/takes/`), where a take is the best of
several seeds: a take of one seed stored there would lie about what it is. A take's file name
is the hash of what it holds (the seed, the LoRA and the hash of its weights, the text, the
reference), so a comparison cut short resumes where it was, and after a point's weights
change only that point's takes are made again. Nothing is adopted and no LoRA, reference or
run is changed.

**The measures.** For each take: the distance of its voice print to the centre of the voice's
references (smaller is better), the fidelity of the words heard to the line (`text_score`),
and the score of the take's check (`verdict_score`). A line where one take failed is left out
of every variant's means and counted (`failed_lines`); the command then ends in error with
the count, the failure's text in the details.

**The noise of a measure.** For each measure, the mean gap between the two seeds of one line,
without the LoRA: what the measure moves by chance alone. A point is a `gain` on a measure
when its mean gap to the base, in its favour, is beyond the noise; `worse` when the gap
against it is; `within_noise` otherwise, and the command says in words that such a gap proves
nothing. The verdict `gain` is a cautious one: the noise is that of a single line, compared
with a gap averaged over all the lines.

The output gives the means, the noise, each point's verdicts and **the number of resumes of
the run compared** (with the states rebuilt and the returns to step 0 when there are any): a
run often resumed is not quite a run made in one go. Everything is written in
`<run>/compare-<vol>.json` ([formats](formats.md)). For a volume read, a blind `listen`
request is made (one item per line, one sound per variant, first seed): the measures help,
but a LoRA is adopted only once it is heard. For a volume past `read_up_to`, no request is
made and the output holds numbers and paths only.

### Adopting a LoRA

`fullcast cast set-lora <voice> <folder | none> [--volume V]` writes `lora` in the voice's
entry of `cast.json` (in the block of `--volume` when given), or takes it out with `none`. The
folder is relative to the project, or absolute; inside the project it is written relative to
it. The entry's `approved` and `approval` are taken out: the voice is heard again
(`fullcast audition <vol>`) and approved again (`fullcast cast approve`). Only the pointer
changes: no LoRA, run or reference folder is moved or removed, and `cast.json` is written
atomically. A value already in place changes nothing (`unchanged`).

**Refused without a comparison.** A point trained here (a `step-NNNNNNN/` folder in a run
that has a `run.json`) is adopted only when a `compare-*.json` of its run holds the hash of
its current weights: never compared, or changed since, it is refused with "compare it first".
A LoRA from elsewhere (no `run.json` above its folder) is accepted as it is, as is a `lora`
written by hand in `cast.json`. A voice unknown to `cast.json` for that volume, or a folder
without `lora_config.json`, is refused.

A LoRA adopted without `--volume` serves every volume of the voice: a person keeps one voice
from volume to volume. `--volume` is for a voice that changes at that volume. For a volume
past `read_up_to`, the output names neither the voice nor anything of the story: the LoRA's
path and the part of `cast.json` only.
