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
  plans/vol03/07.json
                  the music of a chapter (see Plans of the chapters)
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
catalogue is written, the tracks never probed are probed, and their results are written. The
catalogue is never locked while a file is read, copied or probed. If the command stops between
two steps, the next `add` takes up from the catalogue as written: a track left without a length
is probed again. Past the reading boundary, `add` names tracks by their id only, a path not
found or a folder that cannot be read by its number (see
[Titles](#titles-and-the-reading-boundary)).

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
read by the worker and decoded, the length of the tracks read, and the room `build/music/`
takes.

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

`fullcast music check` reads the catalogue and the settings, then checks the plan of every
chapter that has one (with `--volume`, those of one volume only). It prints one line per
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

**Estimates.** Until a chapter is assembled, its voice is estimated from the length of its text;
until a track is decoded, its length is the one read by the worker at `add`. A timed finding
made on an estimate is a warning, marked `(estimated)`, whatever its level. A cue whose
track has no known length at all is an error (`track_length_unknown`), left out of the timed
rules.

Past the reading boundary, a finding shows codes, numbers and ids only: a cue is named by its
place in the plan (`cue #2`), an unreadable plan by its count of problems, and the detail is
written to `build/private/`, whose path the line gives; a plan without its chapter shows the
chapter's number only. No finding ever names a track's title
or file.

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
| `same_as` | the id of another track that is the same recording; left out until such a link is made |

Every reader refuses an unknown key, another format, a duplicate id or a `same_as` naming an
unknown track, and names every fault at once.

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
