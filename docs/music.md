# Music under the narration

```
fullcast music init [--project FOLDER]
fullcast music add [PATH ...] [--project FOLDER]
fullcast music status [--project FOLDER]
fullcast music check [--volume VOLUME] [--project FOLDER]
fullcast music render VOLUME [CHAPTER ...] [--project FOLDER]
fullcast music recognize SOURCE [EPISODE ...] [--project FOLDER]
```

A work can have music under its narration: tracks you own, laid under the chapters at a level
the voice stays clear over. Everything about the music of a work lives in its `music/` folder,
apart from `project.toml`: a volume without music is made exactly as before. Every example on
this page is invented.

## The `music/` folder

```
music/
  music.toml      settings: where the tracks are, which titles may show, levels, placing
  library.json    the catalogue: every track taken in, known by its content
  sheets/t0012.json
                  what a track is and what it is for, in your words (see Track sheets)
  plans/vol03/07.json
                  the music of a chapter (see Plans of the chapters)
  analysis/t0012.json
                  the form of a track (see The form of a track), written by
                  fullcast music analyze
  .gitignore      leaves the lock out of git
  .lock           taken while a command writes the shared music files
```

`music/` holds text only: version it as you version `annotations/`. Your audio files stay
where they are, outside the project, and are only read.

**The lock.** The shared music files are written under an operating-system lock on
`music/.lock`, the way `fullcast produce` locks a volume: the system drops it when the command
ends, however it ends. A second command that wants to write waits a few seconds, then stops
with an error saying another command is writing; run it again once that one is done. Before
`fullcast music init`, there is no lock to take: a command that would write the music files
stops and says to run `fullcast music init`, and makes nothing.

## `fullcast music init`

`fullcast music init` makes `music/` with `music/music.toml` (every setting at its default)
and `music/.gitignore`. Run again, it never rewrites a `music.toml` that exists, and says so;
it puts back a missing `.gitignore`. It writes nothing in `project.toml`.

## `fullcast music add`

`fullcast music add` takes your tracks into the catalogue, `music/library.json`. Without a
path it reads every `[[tracks]]` folder or file of `music/music.toml`; with paths, those
folders or files. A folder is read with its subfolders; the files it takes are those ending
in `.flac`, `.mp3`, `.m4a`, `.aac`, `.ogg`, `.opus`, `.wav`, `.aiff` or `.wma`.

A track is known by its content (its SHA-256), not by its name. What `add` reads, and when:

- **A file already in the catalogue at the same path and with the same size** is not read at
  all: the size is the sign of a change. A second `add` with nothing new reads no file.
- **Any other file** (new, moved, or of another size) is read whole once. A file read where
  it is has its SHA-256 counted on this computer; a file that goes through a passing copy
  (below) has it counted during the copy, and the worker reads the copy: still one reading.
- **A track never probed** (its length, format and tags not read yet, or its probe failed)
  is probed by the worker (no GPU needed) at this `add` or the next one; if its file is known
  and unchanged, only the probe reads it.

`add` first says how many files it found, how many it will read and their size. A first `add`
of a library on a network share moves it through the network once.

- A new content is a new track, with the next id (`t0001`, `t0002`… in the order taken in).
- A file with the content of a known file is another file of that track: no new id.
- A known file found at another path, its old path gone, has moved: the track keeps its id
  and its path is updated.
- Other content at the path of a known file, of another size, is a new track; the old track is
  said to miss that file. A track's first file never changes content without a word.

Files go by batches of at most 1 GB. For each batch: the files are read (or copied), the
catalogue is written, the tracks never probed are probed, and their results are written; then
the tracks without a fingerprint are fingerprinted, and the same recordings linked (below). The
catalogue is never locked while a file is read, copied, probed or fingerprinted. If the command stops between
two steps, the next `add` takes up from the catalogue as written: a track left without a length
is probed again. Past the reading boundary, `add` names tracks by their id only, a path not
found or a folder that cannot be read by its number (see
[Titles](#titles-and-the-reading-boundary)).

**Same recordings.** Each track `add` reads is also fingerprinted by its sound (the worker,
no GPU needed: `build/music/fingerprints/t0012.npy`), and compared with every track already
fingerprinted; `add` gives a line of progress per batch (`fingerprints: N made, X of Y files
read`). A track known and unchanged that has no fingerprint yet is read once for it. Three cases:

- **A file identical to the byte** (the same SHA-256) is one track: it joins that track's
  `files[]`, with no id of its own.
- **The same sound, proven**: at least `same_share` of their fingerprints match at one constant
  offset (`[library]` in `music/music.toml`, `0.5` by default), that offset is under 0.5 s, and
  their lengths are equal within 2 s. The two tracks compared get a `same_as` link, from the more
  recent to the older (the other way when the more recent already has one). Each keeps its id,
  its first file, its decoding, its sheet, its analysis, its transitions and the plans that cite
  it: nothing is merged.
- **Probable**: the same offset and lengths, with a share from 20 % to under `same_share` (an
  instrumental version of a song may share that much), or any other match (a short version, an
  edit, an excerpt). It is only **proposed**, in `build/music/similar.json` (`kind` `same_as` or
  `excerpt_of`, with `track`, `of`, `share`, `offset_s`), never in `music/`. A proposal has no
  effect until you write it in a sheet (`same_as`, `excerpt_of`); nothing is deduced from two
  proposals. `add` gives their number in one line.

A track and the tracks linked to it, step by step, make its **group**: whatever is counted as
"already laid" or "already done" counts for the whole group, never by title. You may declare a
link the fingerprints did not see in a sheet's `same_as` (see [Track sheets](#track-sheets)).

**A link made wrongly** is undone in a sheet: name the other track in `distinct_from` (either
side). The link no longer counts at once, and the next `add` removes it from the catalogue; the
pair is never linked nor proposed again. A proposal is withdrawn the same way. In a chain (`a`
linked to `b`, `c` linked to `b`), refusing `b`–`c` takes `c` out of the group.

A sheet that cannot be read stops `add` before it writes anything. If `add` stops after
fingerprints were made but before their matches were applied, those fingerprints are removed:
the next `add` makes and compares them again.

**Passing copies.** The worker runs in a container, which reads a file outside the project
through a mount; it cannot mount a network drive. So a file of a `[[tracks]]` entry whose
`copy` is `always`, or `auto` on a network share (a `\\server\share` path, or a drive of the
network type on Windows), is first copied into `build/music/sources/`, named by its content,
and the worker reads the copy. If the container cannot start with its mounts, the files of the
batch that were read from outside the project are taken again once, by copies; if the worker
cannot find a file the computer can read, that file is taken again once, by its copy. A
batch's copies are removed as soon as it is done, even when it fails; only a command killed
outright can leave some in `build/music/sources/`. `copy = "never"` never copies. A path given
on the command line, outside every `[[tracks]]` entry, is read as `auto`.

## `fullcast music status`

`fullcast music status` gives the catalogue in numbers: how many tracks, how many have been
read by the worker and decoded, the length of the tracks read, the room the music takes by kind
(below) and the room left on the disk.

`fullcast music status vol03` gives a volume: how many chapters have a plan, and how many have
cues; for each of those, whether its mix is `fresh` (it carries its chapter's current print),
`stale` or `missing`, with its coverage; the ids of the catalogue's tracks no plan of the volume
uses; the room taken, and the room the volume's mixes take once made. It prints numbers, ids
and paths only, so it says nothing of a volume past the reading boundary.

### Room on the disk

| What | Where | Weight | Kind |
|---|---|---|---|
| Voice chapter | `build/chapters/<vol>/` | 0.69 GB per hour (mono float WAV) | never removed |
| Mix of a chapter | `build/chapters/<vol>/<CC>.mix.flac` | about 0.45 GB per hour (estimate) | `mixes` |
| Decoding of a track | `build/music/decoded/` | about 6 MB per minute | `decoded` |
| Sounds heard in the page | `review/requests/<id>/media/` | about 2 MB per transition | `listened`: never removed |
| Listening sounds waiting | `build/music/listen/` | the same | `pending` |
| Passing copies | `build/music/sources/` | a batch of at most 1 GB | `copies` |
| Extracts to hear again | `build/music/relisten/<vol>/` | a few MB per chapter | `relisten` |

A 10-hour volume takes 3 to 4.5 GB of mixes, besides the voice already there.
`fullcast music render` (and the `music` step of `fullcast produce`) says, before mixing, the
room the mixes to make need (each chapter's voice, plus the lead-in and the tail the settings
allow) and the room left; with less room left than needed it mixes nothing, and says both
numbers.

## `fullcast music clean`

`fullcast music clean vol03` lists what can be made again, file by file with its weight, and
the total; it removes nothing without `--yes`. Without a volume, the mixes and extracts of every
volume are counted. Each option chooses a kind; with none, all three:

- `--mixes`: the mixes of the volume (`<CC>.mix.flac`, `<CC>.mix.json`, a `.part` left by an
  interrupted rendering) and its extracts to hear again. The next `fullcast produce` mixes
  them again by itself.
- `--decoded`: the decodings of the tracks that no plan of any volume and no entry of
  `music/transitions.json` names. One is made again at its next need.
- `--listen`: the listening sounds that a request has already copied (its copy is in the
  request's `media/` folder), and the passing copies left in `build/music/sources/` (not the
  cues of a media source, in its subfolders). A sound of a request not copied yet is kept.

With no option, `fullcast music clean vol03` also removes the decodings and the listening
sounds of the whole work, not only those of `vol03`: they are not tied to a volume, and they
are made again. Removing mixes takes the volume's lock, as `fullcast produce` and
`fullcast music render` do: while one of them works on the volume, `clean --yes` waits a few
seconds, then stops with an error and removes nothing.

**Never removed, by any command:** a file of `review/` (the sounds heard are the proof of a
decision) or of `music/` (catalogue, settings, sheets, plans, registry), a voice chapter or its
timeline, and the decoding of a track a plan or the registry names. Outside `clean`, the tool
removes only its passing copies.

## Decoding

Every instant of the music (a start, a change from one track to another) is counted in the
samples of a track's **canonical decoding**: FLAC, 48 kHz, stereo, 16-bit integers, made by the
worker (ffmpeg, no GPU) from the track's first file (`files[0]`). Its identity is the SHA-256
of its samples, taken interleaved and little-endian (`pcm_sha256`), never that of the file's
bytes, which change with the version of the encoder.

- **When.** A track is decoded the first time the tool needs its sound, never by
  `fullcast music add`: only the tracks that serve are decoded. A track whose decoding is in
  the catalogue and on the disk is not read again.
- **Where.** `build/music/decoded/<track>.flac` (`t0012.flac`), about 6 MB per minute. The
  catalogue keeps its format, its length and its `pcm_sha256` (`decoded`, below). A decoding
  is written beside its place and renamed once whole: a failed decoding leaves nothing.
- **Why it is kept.** Another ffmpeg may decode a compressed or resampled file a little
  differently, and every instant decided on a track is counted in the samples of its
  decoding. So a decoding stays while it serves. One gone from the disk is made again at the
  next need, and the catalogue takes its new `pcm_sha256`.
- **The first file never changes in silence.** Before it is decoded, its content is checked
  against its `sha256` (during the copy, for a file read through a passing copy). A file whose
  content changed is refused for its track, named by its id (`stale_input`); the other tracks
  go on. A file the worker reads from a network share goes through a passing copy, as for
  `add`. The catalogue is written once per batch of files, never while a file is decoded.
- **Every failure is said**, by the track's id and a code: a copy that cannot be made or a
  file that cannot be read (`missing_file`), a changed file (`stale_input`), a decoding that
  failed (`failed`). A decoding made again whose samples differ from those in the catalogue
  is said too (`decoded again: samples changed`).

## Plans of the chapters

The music of a chapter is its plan, `music/plans/<volume>/<chapter>.json`
(`music/plans/vol03/07.json`), written by the plugin's agent, never by a command: no command
chooses a track. A chapter without a plan has no music. A plan whose list of cues is empty
says "no music in this chapter, on purpose" and makes no mix.

```json
{"format": 1, "volume": "vol03", "chapter": "07",
 "notes": "The storm scene carries the chapter; silence for the letter.",
 "cues": [
  {"id": "storm", "track": "t0012",
   "at": {"segment": "0042", "edge": "start"},
   "anchor": {"track_s": 48.0, "pass": 1},
   "end": {"how": "track_end"},
   "why": "The rise ends on the lightning strike of segment 0042."},
  {"id": "letter", "track": "t0044", "at": {"segment": "0120", "edge": "start"},
   "end": {"how": "fade", "fade_s": 4.0, "reason": "the track ends on a loud chord"},
   "gain_db": -6.0, "why": "Quiet theme under the reading of the letter."}],
 "needs": [{"cue": "storm", "track": "t0012", "missing_s": 40,
            "reason": "a longer return to hold the scene"}]}
```

| Top-level key | Meaning |
|---|---|
| `format` | `1` (the integer) |
| `volume`, `chapter` | the volume and the chapter of the file's place |
| `notes` | optional: the agent's notes on the chapter as a whole |
| `cues` | the cues, in the order they play |
| `needs` | optional: what is missing to hold a scene (`cue`, `track`, `missing_s`, `reason`); the cue is written without it |

| Field of a cue | Meaning |
|---|---|
| `id` | a label, unique in the plan |
| `track` | the track's id (`t0012`) |
| `at` | the segment of the text (`segment`: its `id` in the chapter's annotation) and its edge (`start` or `end`) where the cue starts |
| `lead_in_s` | optional: the music starts alone so many seconds before the first sentence (a **lead-in**, at most `intro_max_s`). Only on a cue at the start of the chapter's first spoken segment, and without `anchor` |
| `anchor` | optional: the instant `track_s` (seconds) of the track, at its `pass`-th passage (default 1), falls on `at`. Without it, the start of the cue falls on `at`. A start wanted before the first sentence becomes a lead-in |
| `enter` | `start` (the default): the track plays from its first sample |
| `path` | the changes taken inside the track, in order; empty (the default): the track plays in one piece |
| `cover_to` | optional: a segment and edge the music should last to |
| `end` | `how` the cue ends: `track_end` (the track ends by itself) or `fade` (`fade_s`, more than 0, and `reason` required: a fade-out over the last `fade_s` seconds); `stop` and `cross` name a `transition` |
| `gain_db` | optional: the cue's own cut, in dB (0 or less; default 0) |
| `relay` | optional: `true` when the cue follows the previous one on purpose, without a sentence between them |
| `reserved_use` | optional: what a track kept for special moments is used for here |
| `why` | required: the reason for the choice, in the agent's words |

**Not handled yet.** A cue that enters elsewhere than at its track's start (`enter`), takes
changes inside its track (`path`), or ends on a stop or a crossing into the next cue (`end.how`
`stop` or `cross`) is read, but refused by the check for now (`not_supported_yet`): those need
the changes you will have heard and kept, which come later.

**Fade shapes of a change.** A change's fade (`samples` long, `N`) takes one of four shapes:
`linear` and `power` (an even `N`, centred on the splice, `x = (k + 0.5) / N`), and `ramp`
(`1 − r` out, `r` in) and `sqrt` (`sqrt(1 − r)` out, `sqrt(r)` in) with `r = k / (N − 1)`, whose
first sample is the track left alone and last the track taken up alone, and whose `N` may be
odd. A splice made elsewhere "by overlap" (the `k` samples before the departure point `d` mixed
with the first `k` from the point taken up `v`, playing on at `v + k`) is taken up as heard
with `from_sample = d − (k − k // 2)`, `to_sample = v + k // 2`, `fade_samples = k` and the shape
`ramp` or `sqrt`.

**Where a cue falls.** Every instant is counted in samples at 48 kHz. The wanted start of a cue
is the instant of `at` in the assembled chapter, minus the place of its anchor in what the
track plays (or minus its lead-in). Music may start in a pause of the voice of at least 0.4 s
between two takes, or at the opening of the chapter, which counts as a pause of `intro_max_s`
before the first sentence. The time after the last sentence is never an allowed start: a cue
at the `end` edge of the chapter's last segment is brought back before the last take. The start
kept is the allowed start nearest the wanted one, never before the end of the previous cue; a
cue wanted before that end overlaps it. When no pause is left after the previous cue, the cue
starts after the last sentence, never inside a take, and that move is said. When the segment of `at` does not open its take (lines of
one voice put into one take), the edge of the take is used. A start wanted before the opening
is brought back to it. When the first cue starts before the voice, the mix opens on the music
alone and the voice comes in after it; it ends with the voice, or with the music while it goes
on (at most `outro_max_s`). Nothing fades by itself: a cue that runs on too long is a fault of
the plan.

## `fullcast music check`

`fullcast music check` reads the settings, checks the library (catalogue, files, sheets),
then checks the plan of every chapter that has one (with `--volume`, those of one volume only). It prints one line per
finding, `<level> <code> <volume>/<chapter> cue <id>: <what>`, then a total, and ends with exit
code 1 when there is an error. An error stops a chapter from being mixed; a warning does not.
Before `fullcast music init`, it says to run it, and reads nothing.

Static rules, always:

| Code | Level | What it refuses |
|---|---|---|
| `plan_invalid` | error | a plan that cannot be read or is malformed: an unknown key, a wrong value, a format other than `1`, a positive `gain_db`, an `end.how` other than the four words (every problem of the file named at once) |
| `track_unknown` | error | a track not in the catalogue |
| `track_length_unknown` | error | a track whose length is not known, neither decoded nor read by the worker: the mix would refuse the plan; `fullcast music add` reads it |
| `segment_unknown` | error | a segment of `at` or `cover_to` not in the chapter's annotation (or never spoken) |
| `why_empty` | error | a cue without its reason |
| `fade_incomplete` | error | `end.how = "fade"` without `fade_s` or without `reason` |
| `lead_in_misplaced` | error | `lead_in_s` elsewhere than at the start of the first segment, with `anchor`, or beyond `intro_max_s` |
| `cue_without_at` | error | a cue without `at` |
| `anchor_pass_missing` | error | an anchor the track does not reach `pass` times (a second passage asked of a track played in one piece, or an instant past its end) |
| `not_supported_yet` | error | `enter` other than `start`, a `path`, `end.how` `stop` or `cross`: not handled yet |
| `plan_without_chapter` | warning | a plan for a chapter that is not a kept, annotated chapter of the volume: it is never mixed, and it is not checked further |

Timed rules: the cues that pass are placed as the mix will place them, on the chapter's
voice.

| Code | Level | What it says |
|---|---|---|
| `overlap` | error | a cue wanted before the end of the previous one (with how far before) |
| `past_outro` | error | music more than `outro_max_s` after the last sentence |
| `gap_short` | warning | less than `min_gap_s` between two cues, without `relay` |
| `relaunch_soon` | warning | the same track started again less than `relaunch_pause_s` after it ended |
| `moved` | warning | a start moved more than `anchor_tolerance_s` from the one wanted (with the distance) |
| `intro_clamped` | warning | an anchor missed because the lead-in is bounded by `intro_max_s` |
| `coverage_low` | warning | music under less than `coverage_warn_below` of the voice (the target is recalled); judged when every cue of the plan could be placed |

Rules of the library, checked first, before the plans (a finding names a track by its id;
its file's path and its sheet's text show as a title does, see Titles and the reading
boundary, and otherwise go to `build/private/`, whose path the line gives):

| Code | Level | What it says |
|---|---|---|
| `file_missing` | error | the file of a track (`files[0]`) is gone |
| `file_changed` | error | the file of a track no longer has the size of the catalogue; `fullcast music add` takes it in again |
| `sheet_orphan` | error | a sheet whose track is not in the catalogue |
| `sheet_invalid` | error | a sheet that cannot be read or has a field of the wrong form (every problem of the file named at once), or a `same_as` the other track's sheet refuses in `distinct_from` |
| `sheet_arrivals_outside` | error | a range of `forbidden_arrivals` that ends past the track's end |
| `sheet_track_unknown` | error | `same_theme_as`, `excerpt_of`, `distinct_from` or `same_as` naming a track not in the catalogue |
| `sheet_grid_invalid` | error | spans of `grid` that overlap, or one that ends past the track's end |
| `decoded_missing` | warning | a decoding the catalogue knows, gone from the disk: it is made again at its next need, so `fullcast music clean --decoded` never makes an error |
| `sheet_missing` | warning | tracks without a sheet |
| `analysis_stale` | warning | analyses that speak of another decoding than the one in place (or that can no longer be read): `fullcast music analyze` makes them again |
| `analysis_degraded` | warning | analyses made without the beats model (mode `degraded`): their bars are unreliable |

The four warnings about single tracks (`decoded_missing`, `sheet_missing`, `analysis_stale`,
`analysis_degraded`) come as one line per code, with their number and the path of a file under
`build/music/check/` that lists the track ids; errors come one line per fault.

A track's length is its decoding's, else the one read at `add`; with neither, the rules that
need it are not judged.

**Estimates.** Until a chapter is assembled, its voice is estimated from the length of its text;
until a track is decoded, its length is the one read by the worker at `add`. A timed finding
made on an estimate is a warning, marked `(estimated)`, whatever its level. A cue whose
track has no known length at all is an error (`track_length_unknown`), left out of the timed
rules.

Past the reading boundary, a finding shows codes, numbers and ids only: a cue is named by its
place in the plan (`cue #2`), an unreadable plan by its count of problems, and the detail is
written to `build/private/`, whose path the line gives; a plan without its chapter shows the
chapter's number only. No finding ever names a track's title; a track's file and its sheet's
text show only as a title would.

## `fullcast music render`

`fullcast music render vol03` mixes the chapters of `vol03` that have a plan with cues; with
chapter numbers (`fullcast music render vol03 07 08`), those only. In order:

1. The plans are checked as by `fullcast music check`. An error stops everything before any
   chapter is mixed: its lines are printed, and the command to run again is given.
2. The tracks the plans cite are decoded where needed (see Decoding).
3. One worker session mixes the chapters, one by one, in the book's order. A chapter whose
   mix carries its current print (below) is left as it is: `mix unchanged`.

It takes the volume lock of `fullcast produce`: it is refused while a `produce` of the same
volume runs. It asks for assembled chapters: a chapter with a plan but no voice yet is refused,
by its path. A stop or a pause asked in `build/control.json` is honoured between two chapters.
Past the reading boundary, it prints numbers, ids, codes and paths only.

**The print of a chapter** says whether its mix is still the one its inputs would make: the
digest of its plan, the settings that change a rendering, the versions of the rendering and of
the geometry, and, by size and time, the voice chapter, its timeline and the decodings of the
tracks it cites. A chapter assembled again, or whose plan changed, is mixed again; the other
chapters are not.

### The mix of a chapter

`build/chapters/vol03/07.mix.flac` is the chapter with its music: FLAC, stereo, 48 kHz, 16
bits. The voice chapter (`07.wav` and its timeline) is never changed. The worker writes
`07.mix.flac.part`; the tool renames it, then writes `07.mix.json`, so that a mix interrupted
halfway is never taken for a finished one. A `.part` left behind is removed before the chapter
is mixed again. Excerpts to listen to again are written to `build/music/relisten/vol03/07/`.

`07.mix.json` holds numbers, ids, digests and codes, never a text nor a title:

| Field | What |
|---|---|
| `format` | `1` |
| `volume`, `chapter` | `vol03`, `07` |
| `kind` | `chapter` |
| `renderer`, `geometry` | the versions of the rendering and of the geometry |
| `audio`, `audio_size`, `audio_mtime_ns` | the name of the mix, its size and time: a mix whose file does not match is refused and mixed again |
| `rate`, `channels`, `samples`, `seconds` | `48000`, `2`, the length of the mix |
| `voice` | `audio_size`, `audio_mtime_ns`, `samples`, `rate` of the voice chapter read |
| `voice_offset` | the sample of the mix where the voice starts (the music's lead-in): an instant `t` of the voice is at `voice_offset + t × 48000` |
| `tail` | samples of music after the voice's end |
| `source` | `plan_sha256` (the plan's digest), `bookends_sha256` (`null` for a chapter of the book) |
| `settings_sha256` | the digest of the settings that change a rendering |
| `fingerprint` | the chapter's print when it was mixed |
| `cues` | per cue: `id`, `kind`, `chain`, `track`, `pcm_sha256`, `start_sample` and `end_sample` in the mix, `track_to` (the sample of the track reached at its end), `shift_s` (how far its start was moved), `path`, `gain_db` |
| `coverage` | the share of the voice with music under it, from 0 to 1 |
| `warnings` | closed codes, `code:chain` (`gap_short:1`) |

### The book

A volume whose chapters have no mix makes the mono book of today, byte for byte: same inputs,
same encoding, same loudness ([formats.md](formats.md), section 12). As soon as one chapter
has a mix that matches its voice chapter and its plan, the book is **stereo, 48 kHz**, AAC:

- a chapter with a mix enters by its mix, the others by their voice chapter. A chapter's
  mark is at the start of its mix, lead-in included: who jumps to it hears the lead-in, then
  the voice. Each boundary has its own silence, two seconds unless said otherwise;
- **gain 1 in each channel, everywhere.** In a mix the voice is copied as it is into both
  channels. At the encoding, each mono voice chapter is brought to the book's format input by
  input (`pan=stereo|c0=c0|c1=c0`, its rate converted explicitly, the silences written in
  stereo at 48 kHz), never by ffmpeg's default downmix;
- **the book's gain is the one the voice alone asks.** The loudness is measured on the voice
  chapters of the text, in mono, with the measure of the mono book; that gain is applied as
  it is to the stereo encoding, with the same limiter. A volume made with and without music
  has its voice at the same gain (within 0.5 dB, the book's peak bound included);
- so a stereo book, measured by a device, reads about 3 dB over the target: the voice is at
  the target, as in the volumes without music, and the music adds to it.

### In `fullcast produce`

`fullcast produce` runs the rendering as its `music` step, between the extracts and the book,
under its own volume lock; a plan in error stops the chain there, and the message also names
`fullcast produce vol03 --no-music`, which makes the book of the voice alone without the step
([produce](produce.md)). The step runs again by itself when a mix is deleted or replaced.

## `fullcast music recognize`

`fullcast music recognize anime-s1` finds which tracks of the catalogue are heard in the
episodes of the media source `anime-s1` (see [media](media.md)), and when; with episode codes
(`fullcast music recognize anime-s1 e03 e04`), those only. In order:

1. The tracks of the catalogue that have no fingerprint yet are fingerprinted, by passing
   copies where needed (as by `fullcast music add`): `build/music/fingerprints/t0012.npy`. A
   track fingerprinted once is not fingerprinted again.
2. Each episode's track without voices (music and effects, made by `fullcast media prepare`) is
   searched for those fingerprints, by sliding windows; the windows of one track at one offset
   that follow each other make one passage. An episode whose track without voices is missing
   or out of date is skipped, and the command to prepare it is printed.

It prints one line per episode: its code, the number of passages and their minutes. Nothing
else, past the reading boundary or not: no title, no file name, no worker's error text (an
error shows its code only).

### The cues of an episode

`build/music/sources/anime-s1/e03.cues.json`:

| Key | Holds |
|---|---|
| `format` | `1` |
| `source`, `episode` | `anime-s1`, `e03` |
| `cues` | per passage: `start` and `end` in seconds of the episode, `track` (its id), `track_offset` (where in the track the passage starts, in seconds), `votes` (how many hashes agree), `pass` (`strict`), `confirmed` (`null`: not heard by you yet) |

No text and no title: it is written for a hidden episode as for any other.

## Transition requests

A loop, a jump, an entry, a stop or a crossing enters a plan only once you have heard it and
kept it. You hear it in the Requests tab of the local page ([ui.md](ui.md)), through a
request of kind `transition` ([formats.md](formats.md), section 13): one item per transition,
each with one listening sound, the splices marked on its player, two answers (keep, refuse),
the defects heard and a remark. `k` keeps and `r` refuses the transition whose item holds the focus
(outside a text field, in that tab only), and the next transition comes into view.

```json
{"kind": "transition", "title": "Loops of t0012", "anonymous": true,
 "items": [{"id": "x00041", "question": "Keep this transition?", "transition": "x00041", "splices": [10.0],
            "variants": [{"label": "t0012", "audio": "build/music/listen/x00041.flac"}],
            "facts": [{"label": "Kind", "value": "loop, 8 bars"}],
            "defects": ["rhythm breaks", "a note carries over", "wrong place", "too abrupt"]}]}
```

| Item field | Rule |
|---|---|
| `transition` | required: the registry entry, `x` and five digits; only its form is checked here |
| `splices` | required: where each splice falls in the sound, in seconds, increasing, at least one |
| `variants` | exactly one: `label` is the track's id (`t0012`, or `t0012 → t0033` for a crossing), never its title; `audio` is the listening sound, copied under an opaque name |
| `select` | `one` only (the default) |
| `options`, `other` | refused |

`blind` is refused. The answer has the usual form (`answer.json`, [formats.md](formats.md),
section 13.2): `chosen` is `["keep"]` or `["refuse"]` (exactly one; `chosen_labels` is the
same), `defects` is keyed by the item's one sound, `other` is refused, and a skipped item
(`"skipped": true`, no choice, no defect) stays to be heard again. An answer once submitted is
never replaced. A transition request written by an older version, stored as it was given, is
read without its items: the page lists it as open, says it cannot show it, and takes no
answer for it.

## Titles and the reading boundary

A track's title, its file name, its folder name and its path are the work's content. Without
a reading boundary (`read_up_to` left out of `project.toml`) they show. With one, a command
shows a track's title only if you named its id in `[titles] shown` of `music/music.toml`;
any other track shows as its id (`t0012`). The error text of the worker, which may hold a
path, then shows only for those tracks too; the others show its code only (`missing_file`,
`failed`).

## `music/library.json`

Written by `fullcast music add` (under the lock), never by hand. A JSON object:

```json
{
  "format": 1,
  "next": 13,
  "tracks": [
    {
      "id": "t0012",
      "name": "the-mill-on-the-hill.flac",
      "folder": "invented-album",
      "files": [
        {"path": "D:/music/invented-album/the-mill-on-the-hill.flac",
         "sha256": "9f2c…", "size": 31457280}
      ],
      "title": "The Mill on the Hill",
      "album": "Invented Album",
      "seconds": 187.4,
      "codec": "flac"
    }
  ]
}
```

| Field | Meaning |
|---|---|
| `format` | `1` |
| `next` | the number of the next id: an id is never given twice, nor renumbered |
| `tracks[].id` | `t` and digits (`t0012`), given in the order tracks are taken in |
| `name`, `folder` | the file's name and its folder's name when it was taken in; they count as a title |
| `files[]` | `{path, sha256, size}`: an absolute path with forward slashes, the SHA-256 of the file's bytes, its size in bytes. `files[0]` is the one decoded and never changes content without a word; the next ones have the same content elsewhere |
| `title`, `album`, `seconds`, `codec` | tags, length in seconds and codec read by the worker; left out until the track is read, and left out when the file has no such tag. A label only, never an identity |
| `decoded` | `{rate, channels, bits, samples, pcm_sha256}` of the track decoded for use (FLAC, 48 kHz, stereo, 16-bit); left out until the track is first used |
| `same_as` | the id of another track that is the same sound, proven by the fingerprints (see [`fullcast music add`](#fullcast-music-add)); left out until such a link is made |

Every reader refuses an unknown key, another format, a duplicate id or a `same_as` naming an
unknown track, and names every fault at once.

## Track sheets

`music/sheets/t0012.json` says what track `t0012` is and what it is for. You write it, or the
plugin's agent writes it **on your word** (what you said of the track after hearing it): never
from an automatic label. No command writes, repairs or removes a sheet; `fullcast music check`
reports a sheet it cannot read (`sheet_invalid`) and leaves it as it is. A track without a sheet
reads as an empty one. A JSON object, `format` `1`, every other field optional:

```json
{
  "format": 1,
  "description": "A slow theme on a lone flute, warm, then a little sad.",
  "mood": ["calm", "warm"],
  "energy": 1,
  "vocals": "none",
  "use_for": ["a quiet morning at the mill"],
  "avoid_for": ["a fight"],
  "theme_of": ["the miller"],
  "reserved_for": "",
  "forbidden_arrivals": [[12.5, 12.5], [40.0, 44.0]],
  "forward_only": false,
  "same_theme_as": ["t0031"],
  "excerpt_of": "",
  "distinct_from": [],
  "same_as": [],
  "grid": [{"from_s": 0.0, "to_s": 60.0, "bpm": 132.0, "downbeat_s": 0.25, "beats_per_bar": 4}],
  "notes": ""
}
```

| Field | Meaning |
|---|---|
| `description` | what you say of the track |
| `mood` | words for its mood |
| `energy` | `1` (quiet) to `3` (strong), an integer |
| `vocals` | `none`, `sung` (a song: laid `song_gain_db` lower under the voice), `choir`, or `unknown` (the default) |
| `use_for`, `avoid_for` | what to lay it on, and what not to |
| `theme_of` | the characters, places or ideas it is the theme of |
| `reserved_for` | the one use it is kept for |
| `forbidden_arrivals` | ranges `[from_s, to_s]` of the track (a point when both are equal) where no transition and no entry may arrive |
| `forward_only` | `true`: a track that moves forward; never played backward |
| `same_theme_as` | tracks you recognised as the same family |
| `excerpt_of` | the track this one is a short version or an edit of, as you recognised it |
| `distinct_from` | tracks wrongly linked to this one as the same recording, or wrongly proposed as related: never linked nor proposed again |
| `same_as` | tracks you know are the same recording as this one, though the fingerprints did not link them: they join its group. A track named both here and in `distinct_from` (in this sheet, or in the other's) makes the sheet invalid |
| `grid` | bars made by hand, span by span: from `from_s` to `to_s`, at `bpm`, a bar starting at `downbeat_s` (inside the span), `beats_per_bar` beats; it wins over the analysis |
| `notes` | free text |

Every reader refuses an unknown key, another format, a `vocals` other than the four words, an
`energy` outside 1 to 3, and names every fault of the file at once. Only `vocals` changes a
mix: changing it mixes again the chapters that lay the track; changing a text does not. The
text of a sheet counts as a title: past the reading boundary it shows only for the tracks of
`[titles] shown`. A sheet says nothing of whether a title may show.

## The form of a track

### `fullcast music analyze`

```
fullcast music analyze t0012 t0013     # these tracks
fullcast music analyze --all           # every track of the catalogue
fullcast music analyze --all --no-gpu  # without the beats model
```

For each track it decodes it first if needed (see Decoding), then measures its beats and
downbeats with the beats model of the engine image, in the worker, with the GPU (it waits for a
generation that holds the GPU, as any model does), then computes its form without the GPU. The
form is written by the worker under `build/music/analysis/`; the command reads it back with a
strict reader and only then writes it to `music/analysis/<track>.json`: nothing else under
`music/` changes, and an analysis that is not well formed never enters it. The beats the
model gave are kept in `build/music/beats/<track>.json` (`{"format": 1, "pcm_sha256",
"beats": [s...], "downbeats": [s...], "bpm"}`, seconds); the file serves only the decoding
whose `pcm_sha256` it carries.

A track is analysed only when it has no analysis, or when its decoding's samples, its sheet's
`grid`, its beats file or the analyzer's version changed since; otherwise it is left as it is.
A `full` analysis carries its own beats: a decoding made again with the same samples, or a
beats file removed, changes nothing. A `degraded` analysis made for want of the model is
measured again by the next `analyze` with the GPU (not with `--no-gpu`); one degraded because
the model found no pulse is left as it is. A `full` analysis is never replaced by a degraded
one: when the model cannot run (`--no-gpu`, an image without it), such a track is left as it
is, and a count says so. One line per track analysed, with its mode; a total at the end. Past
the reading boundary the lines carry track ids, codes and numbers only (a worker's error text
shows only for a track whose titles may show). A run that analyses at least one track records
a `music_analyzed` event (`tracks`, `degraded`); a run with nothing to analyse records none.

**Where the bars come from: the three modes.**

| Mode | Beats and downbeats from | |
|---|---|---|
| `manual` | the sheet's `grid` (see Track sheets) | your grid always wins; the beats model is not run for that track, and the grid is never written over |
| `full` | the beats model | |
| `degraded` | a fallback without the model (an onset beat tracker): beats, no downbeats | sections are not moved onto bars, there are no phrase starts, novelty peaks nor repeats; the mode is said at `analyze`, by `show`, and by `fullcast music check` (`analysis_degraded`) |

A grid made by hand puts, span by span, a beat every `60 / bpm` seconds through `downbeat_s`,
from `from_s` up to `to_s`, and a downbeat every `beats_per_bar` beats from `downbeat_s`.

`--no-gpu` does without the model: the tracks to analyse that have no beats file of their
decoding are analysed `degraded` (a beats file already made is used), except those that have a
`full` analysis, left as they are. When the engine image has no beats
model (an image built before it), the command says the worker's line, "the beats model is not
in this engine image: rebuild the image (docs/install.md, section 4)", and goes on `degraded`.
Any other failure of the model (its weights neither in the model cache nor downloadable, a
file that is not the pinned one) stops the command on the worker's line, before any analysis
is written: run it again once that is fixed, or with `--no-gpu`. The first use downloads the
model's weights (one file of about 81 MB) into the model cache, checked against their pinned
checksum. A model that finds no beat at all in a track counts as no model for it: `degraded`.

### `music/analysis/<track>.json`

Every instant is in samples of the track's canonical decoding (48 kHz).

| Key | What it holds |
|---|---|
| `format` | `1` |
| `track`, `pcm_sha256` | the track, and the decoding the analysis speaks of |
| `analyzer` | `{name, version, mode}`: `fullcast-form`, its version, and the mode above |
| `degraded` | in mode `degraded` only, why: `no_model` (the beats model was not run: `--no-gpu`, or an image without it) or `no_beats` (it ran and found no beats or no downbeats: a track without a pulse). Absent from analyses written before it |
| `bpm`, `beats`, `downbeats` | the tempo, the beats and the downbeats |
| `sections` | `{start, end, kind, level_db, slope_db_10s, brightness}`; `kind` one of `settle`, `ambient`, `rise`, `loud`, `fall`, `stop`, `silence`, `end`; levels in dB against the track's loud level, the slope in dB per 10 s, the change of brightness |
| `silences` | real silences `[start, end]`: under the 95th percentile minus 38 dB for at least 0.25 s (a dip is not a silence) |
| `articulations` | `{at, kind, confirmed, novelty}`: where the music moves on. `kind` is `section` (a section start), `phrase` (every phrase start, four bars from a section start, confirmed or not), `novelty` (a novelty peak off that grid) or `entry` (the attack after a silence, a hit); `confirmed` says a novelty peak falls there; `novelty` the novelty at that downbeat, three decimals (0 off the bars) |
| `repeats` | `{a, b, bars, score, gap_db}`: two downbeats whose neighbouring bars sound the same, so that going from `b` back to `a` is not heard; `b` is the exact sample of the return, `bars` the bars between them, `score` the waveform correlation there, `gap_db` the sound gap of the bars. Best first (`gap_db - 2 * score` ascending), none left out |
| `key_moment` | `{at, reason}`: the end of the rise, not the loudest point; `null` when there is none |
| `uniform` | `true` when the sections' levels stay within 5 dB: no strong moment to place |

Analysing again never touches the transitions you decided: a point you validated is never moved
onto another grid.

### `fullcast music show`

```
fullcast music show t0012
```

One track: its catalogue entry (length, decoding), the numbers of its sheet (vocals, energy,
forward only, forbidden arrivals, grid spans), then its form: the mode (and whether the
analysis still speaks of the decoding in place), tempo, key moment, sections, silences, every
articulation with its instant, its bar, kind, whether it is confirmed and its novelty, and
every repeat with its two points and their bars, its length in bars, score and gap. When the
track has downbeats, a point's bar is counted from `bar 1` at the first downbeat (a point a
fifth of a second or less before a downbeat counts in that downbeat's bar; a point before the
first downbeat is `before bar 1`); without downbeats the column is left out. An articulation marked `*` is a point a transition
may start or land on: a section or phrase start, or a novelty of 0.3 or more; nothing is left
out of the list. Its title, files and the text of its sheet show when its titles may show (see
Titles and the reading boundary); otherwise they are written to `build/private/` and the
command gives that file's path.

## The transitions register

Every loop, jump, entry, stop or crossing the tool or you propose is written to
`music/transitions.json`, for the whole work, and stays there: proposed, kept or refused. Only
your answer to a transition request keeps or refuses one; no command does.

### `fullcast music propose`

```
fullcast music propose --kind loop --track t0012 --from 48.25 --to 16.5
fullcast music propose --kind entry --track t0012 --to 31.0 --fade-ms 30
fullcast music propose --kind stop --track t0012 --from 92.4 --fade-ms 0
fullcast music propose --kind cross --track t0012 --to-track t0033 --from 40.0 --to 12.0
```

A transition given by its points, in seconds of the track (converted to samples of its
decoding), proposed like the others (origin `manual`) and heard like them. `--from` is where
the music is played up to (excluded; not for an entry), `--to` where it is taken up
(included; not for a stop): the point really taken up, a few milliseconds before the attack,
since nothing is added to it. `--fade-ms` is the fade (0: a cut) and `--shape` its shape
(`linear`, `power`, `ramp`, `sqrt`, see Fade shapes of a change); by default a loop or a jump
fades 5 ms `power`, an entry 30 ms `linear`, a stop is a cut on its silence, a crossing 1 s
`power`. `--to-ending` marks a jump that leads to the real end of the track; `--to-track`
names the track a crossing takes up. Every track named must be decoded (`fullcast music
analyze` decodes it). A proposal off a bar or off an articulation is written as it is: the
facts below say it, they never refuse it. A proposal at the points of an entry already there
(within 20 ms) in the same class of fade is left out; in another class (a cut found too dry,
heard again with a longer fade) it is written.

### `fullcast music reopen`

```
fullcast music reopen x00041
```

Hear a kept or refused transition again, when your taste has changed: a new entry, `proposed`,
with the same points and fade, citing the old one (`supersedes`). The old one stays as it is
until the new one is decided. `fullcast music show t0012` lists the transitions of a track: id,
kind, instants, fade and state.

### `music/transitions.json`

```json
{"format": 1, "next": 42,
 "entries": [{"id": "x00041", "kind": "loop", "to_ending": false, "track": "t0012",
              "to_track": null, "from": 2316000, "to": 792000,
              "fade": {"samples": 240, "shape": "power"}, "pre_roll": 576,
              "silence_after_s": null, "bars": 32, "on_articulation": true, "grid": "full",
              "origin": "sections", "state": "proposed",
              "proposed_at": "2026-12-21T10:00:00+00:00", "decided_at": null, "request": null,
              "item": null, "remark": null, "defects": [], "listen": null, "verified": null,
              "failed": null, "supersedes": null}]}
```

| Field | Meaning |
|---|---|
| `id` | `x` and five digits, given in order, never reused; `next` keeps the following number |
| `kind` | `loop` (back, to play one or more whole sections again), `jump` (any other move within the track), `entry` (a start elsewhere than the beginning), `stop` (an end on a silence), `cross` (to another track) |
| `to_ending` | `true` for a jump that leads to the real end of the track |
| `track`, `to_track` | the track; the other track of a `cross` (`null` otherwise) |
| `from`, `to` | samples of the canonical decoding: played up to `from` (excluded), taken up at `to` (included). An `entry` has `to` only, a `stop` `from` only. `to` already counts the few milliseconds before the attack |
| `fade` | `samples` (0: a cut) and `shape`; an odd number of samples for `ramp` and `sqrt` only |
| `pre_roll` | information: `to + pre_roll` is the attack (12 ms, 576 samples, by default); never read by the rendering |
| `silence_after_s` | a `stop`: the length of the silence that follows (information) |
| `bars`, `on_articulation`, `grid` | facts shown when you listen, never a reason to refuse: the bars between the two points of a loop or a jump; whether every point falls within 20 ms of a section or phrase start, or of an articulation of novelty 0.3 or more; where the bars came from (`full`, `manual`, `degraded`, or `none`: no analysis of the decoding in place, or a degraded one, and then `bars` is `null`) |
| `origin` | `sections`, `repeats`, `silence`, `source` or `manual` (`fullcast music propose`) |
| `state` | `proposed`, `kept`, `refused` |
| `proposed_at`, `decided_at`, `request`, `item`, `remark`, `defects` | when it was proposed and decided, the request and item of your answer, your remark and the defects you heard |
| `listen` | the sound you heard: `{media, pcm_sha256, form, splices, before_s, after_s, geometry, pcm}`; `form` is `splice`, `entry`, `stop` or `loop3`, `splices` the place of each splice in it in samples, `pcm` the decodings it was made from (`{track: pcm_sha256}`) |
| `verified` | the last check that passed: `{pcm, geometry, at, how, max_diff, residual_db}`, `how` being `same`, `rounding` or `tolerance` |
| `failed` | the last check that failed: the same, plus `reason` |
| `supersedes` | the entry this one hears again |

**Its rules.**

- The points and the fade of an entry never change. The sound you heard is written once, the
  state once decided; after that only `verified` and `failed` move. A write that would change
  them, remove an entry or reuse an id is refused, and nothing is written.
- Refused at writing: a fade of an odd number of samples in `linear` or `power`, a fade that
  would leave a track, a point outside the decoding, an `entry` with `from`, a `stop` with
  `to`, a `cross` without `to_track`, a track not decoded.
- **A refusal is never proposed again.** A candidate is known by its kind, its tracks, its
  points to 20 ms and its class of fade (`cut` up to 10 ms, `short` up to 100 ms, `long`
  beyond). A generator never writes a candidate whose points fall within 20 ms of an entry
  already there, whatever its fade and its state; only `fullcast music propose` may bring the
  same points back in another class of fade.
- A plan citing an entry heard again and kept at the same points plays the new one.
- A transition is placed when it is kept and verified for the decodings in place and the
  geometry in use; otherwise it is to verify, or, when its last check failed, to hear again.
- The register is written under the lock of `music/`, read again under it; a register that
  cannot be read is never written over nor repaired: the command stops and names its faults.
  The decodings of its tracks are never removed by `fullcast music clean`.

`fullcast music check` checks it against the catalogue: an entry on a track not in the
catalogue (`registry_track_unknown`), a point outside the decoding (`registry_point_outside`),
`supersedes` naming an entry not in the register (`registry_supersedes_unknown`): errors.

## `music/music.toml`

A TOML file with `format = 1` (the integer: `1.0` is refused). A key left out takes its default. An unknown key, a value out
of range or another format is refused, and every fault of the file is named at once. As soon
as the project has a reading boundary (`read_up_to` set), whatever the volume, the faults go to
`build/private/` and the message gives that path. Times are in seconds, levels in decibels (dB)
or loudness units (LU).

**`[[tracks]]`**: one table per folder or file of tracks, outside the project. None at first.

| Key | Default | Meaning |
|---|---|---|
| `path` | required | a folder or a file, for example `D:/music/invented-album` |
| `copy` | `auto` | `auto`, `always` or `never`: whether a file is first copied for a while into `build/music/` because the container cannot mount its folder (a network share); `auto` decides from the path |

**`[titles]`**: written by you, never by an agent, a skill or a command.

| Key | Default | Meaning |
|---|---|---|
| `shown` | `[]` | track ids (`t0012`) whose title may show even with a reading boundary; any other track shows as its id while `read_up_to` is set |

**`[levels]`**

| Key | Default | Meaning |
|---|---|---|
| `under_voice_lu` | `16.0` | how far below the voice the music sits, in LU (0 or more); both measured the same way, on their mono reduction (the mean of the channels), the music on its audible samples only |
| `pause_lift_db` | `5.0` | how much the music rises in the real pauses of the voice (0 or more) |
| `pause_min_s` | `1.5` | the shortest pause that counts as real (0 or more) |
| `levelling_db` | `[-8.0, 3.0]` | the slow correction towards the track's median level: lowest cut, highest lift |
| `song_gain_db` | `-6.0` | the extra gain of a sung track laid in the background |
| `bookend_level_lu` | `0.0` | the music of an opening or an ending, relative to the voice |
| `bookend_duck_db` | `-10.0` | the same music under an announcement or a credit (0 or less) |

**`[placing]`**

| Key | Default | Meaning |
|---|---|---|
| `anchor_tolerance_s` | `3.0` | how far the voice pause chosen may be from the start wanted |
| `min_gap_s` | `2.5` | the silence between two tracks, unless one hands over to the next on purpose |
| `relaunch_pause_s` | `3.0` | the pause before the same track starts again from its beginning |
| `intro_max_s` | `10.0` | the longest music alone before the first sentence of a chapter |
| `outro_max_s` | `10.0` | the longest music after the last sentence of a chapter |
| `coverage_target` | `[0.60, 0.75]` | the share of a chapter under music aimed at: lowest, highest (from 0 to 1) |
| `coverage_warn_below` | `0.50` | a share under which a chapter is warned about (from 0 to 1) |
| `max_loop_repeats` | `1` | how many times in a row the same return in a track may be played (an integer, 0 or more) |

**`[listen]`**: the sounds made for you to judge a change from one track to another.

| Key | Default | Meaning |
|---|---|---|
| `before_s` | `10.0` | music heard before the change (0 or more) |
| `after_s` | `10.0` | music heard after it (0 or more) |

**`[book]`**

| Key | Default | Meaning |
|---|---|---|
| `bitrate_k` | `128` | the bit rate of a volume's m4b once it has music (stereo), in kbit/s (an integer, 1 or more) |

**`[library]`**

| Key | Default | Meaning |
|---|---|---|
| `same_share` | `0.5` | the share of fingerprints in common (0 to 1) from which `fullcast music add` links two tracks as the same sound without asking you; below it, from 0.2, the link is only proposed. The default is provisional, to be set on a real library |

Example, with one folder of tracks and one title allowed to show:

```toml
format = 1

[[tracks]]
path = "D:/music/invented-album"
copy = "auto"

[titles]
shown = ["t0012"]

[levels]
under_voice_lu = 14.0
```
