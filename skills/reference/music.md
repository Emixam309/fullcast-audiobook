# Music under the narration

```
fullcast music init [--project FOLDER | --alone [FOLDER]]
fullcast music add [PATH ...] [--project FOLDER]
fullcast music status [--project FOLDER]
fullcast music check [--volume VOLUME] [--project FOLDER]
fullcast music render VOLUME [CHAPTER ...] [--project FOLDER]
fullcast music recognize SOURCE [MEDIA_ITEM ...] [--tolerant [--full-mix]] [--confirm] [--project FOLDER]
fullcast music brief VOLUME [CHAPTER ...] [--project FOLDER]
fullcast music pin --volume VOLUME --chapter CHAPTER --segment SEGMENT --track TRACK [--note TEXT] [--project FOLDER]
fullcast music import TABLE [--dry-run] [--project FOLDER]
fullcast music bookends VOLUME [--force] [--project FOLDER]
```

The other steps have their usage in their own sections: `analyze`, `show`, `candidates`,
`propose`, `extract`, `ask`, `record`, `reopen` and `clean`.

A work can have music under its narration: tracks you own, laid under the chapters at a level
the voice stays clear over. Everything about the music of a work lives in its `music/` folder,
apart from `project.toml`: a volume without music is made exactly as before. Every example on
this page is invented.

## Your path, with the plugin

Two skills of the plugin lead the music, for two moments.

- **`prepare-music`**, once per work, then at each new batch of tracks: you say where your
  tracks are, the tool takes them in and measures their form; you hear a passage of each
  track and say what it is, and the skill writes its sheet on your word; then, for the tracks
  a plan needs only, the tool proposes transitions and you keep or refuse each one in the
  page. No listening is asked for the whole library.
- **`score-volume`**, once per volume: `fullcast music brief` writes what the agent reads,
  the `music-planner` agent writes the plans of the chapters, batch after batch, from the
  sheets and the transitions you kept (its rules: [music guide](music-guide.md)), and
  `fullcast music check --volume` checks them before `fullcast produce` mixes them; what a
  plan still misses goes back to `prepare-music`, for those tracks only. The agent names in
  its final message every fade it used as an end and every reserved track it laid: you
  decide.

**The light path.** If you only want plain music under your book, say so when `prepare-music`
asks: you say where your tracks are, and that is all. The AI describes them from what the tool
measures and from their labels, the plans take no transitions (each track plays from its start
and ends by itself or by a fade), and nothing is asked of you. It is two independent keys of
[`music/music.toml`](#musicmusictoml): `[sheets] described_by = "ai"` and `[plans] transitions =
false`. You may correct a sheet at any time, and change a key later without losing anything: no
sheet is rewritten, and the transitions you kept stay in the register.

## Music without a book

The catalogue, the analysis and the transitions also serve music for something else: a game, a
film, a radio show. In a folder that belongs to no work:

```
fullcast music init --alone [FOLDER]
```

It writes a `project.toml` of two lines (`title`, the folder's name, and `music_only = true`),
`music/`, and, if there is none yet, a `build/` that git leaves out. Then name your tracks in
`music/music.toml` (they may be in a subfolder of this folder), and:
`add`, `analyze`, `show`, `candidates` or `propose`, `ask`, `record`. Sheets are only for you: none
is asked for. There is no reading boundary, so titles show. [`fullcast ui`](../../docs/developing/local-page.md) opens on
Tracks. What needs a book (plans, `render`, `produce`...) says so in one line.

**What another program reads.** The decisions are in
[`music/transitions.json`](#musictransitionsjson): take the entries whose `state` is `kept`. Their
points `from` and `to`, and the length of their fade, are in samples at 48 kHz of the track's
[canonical decoding](#decoding), the file `build/music/decoded/<track>.flac`. `listen.pcm` of
the entry names that decoding by its `pcm_sha256`, also in `music/library.json` (`decoded`): the
points hold for those samples only, not for your MP3 or a decoding made elsewhere. The shapes of
the fades are under
[Plans of the chapters](#plans-of-the-chapters), and beats and sections, in the same samples, in
[`music/analysis/`](#musicanalysistrackjson). No command writes a track along its loops, or a
crossing, as a finished sound file.

## The `music/` folder

```
music/
  music.toml      settings: where the tracks are, which titles may show, levels, placing
  library.json    the catalogue: every track taken in, known by its content
  sheets/t0012.json
                  what a track is and what it is for, in your words or the AI's (see Track
                  sheets)
  plans/vol03/07.json
                  the music of a chapter (see Plans of the chapters)
  pins.json       your own choices of a track for a scene (written by `fullcast music pin`)
  analysis/t0012.json
                  the form of a track (see The form of a track), written by
                  fullcast music analyze
  usage/t0012.json
                  the uses of a track seen in a video source, written by the
                  cue-describer agent (see Uses seen in a video source)
  scenes.json     the uses linked to the text of the book, proposed by
                  fullcast music brief (see Scenes of a source linked to the text)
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
it puts back a missing `.gitignore`. It writes nothing in `project.toml`. Outside any work it
refuses, unless you ask for a folder of music alone with `--alone`
([Music without a book](#music-without-a-book)); inside a work, `--alone` is refused.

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
  offset (`[library]` in `music/music.toml`, `0.20` by default), that offset is under 0.5 s, and
  their lengths are equal within 2 s. The two tracks compared get a `same_as` link, from the more
  recent to the older (the other way when the more recent already has one). Each keeps its id,
  its first file, its decoding, its sheet, its analysis, its transitions and the plans that cite
  it: nothing is merged.
- **Probable**: the same offset and lengths, with a share from 5 % to under `same_share` (such a
  pair may be the same recording or a related version, so you decide), or any other match (a short version, an
  edit, an excerpt). It is only **proposed**, in `build/music/similar.json` (`kind` `same_as` or
  `excerpt_of`, with `track`, `of`, `share`, `offset_s`), never in `music/`. A proposal has no
  effect until you write it in a sheet (`same_as`, `excerpt_of`); nothing is deduced from two
  proposals. `add` gives their number in one line (not with `[sheets] described_by = "ai"`).
- **Same first minute** (a second measure, for two editions of one recording the fingerprints
  do not bring together): the worker also keeps the chroma of each track's first minute
  (`build/music/fingerprints/t0012.chroma.npy`; a track fingerprinted before it existed is read
  once more for it). Two tracks whose chromas correlate above 0.9 and whose lengths are equal
  within 2 s are **proposed** as `same_as` (`measure` `chroma`, with its `correlation`; the
  proposals of the fingerprints carry `measure` `fingerprint`), never linked: a likeness of
  pitch classes is a candidate for you to confirm, not a proof. `of` is the track a chapter plan
  already uses, else the older one. To confirm, write `same_as` in a sheet; to refuse for good,
  `distinct_from`. A pair already linked, proposed, declared or refused is not proposed.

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

**Passing copies.** The worker runs in a container (the Windows engine follows the same rule), which reads a file outside the project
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
| Prints of a track (`--instruments`) | `build/music/prints/` | about 200 KB per track | never removed |
| Melody of a track (`--variants`) | `build/music/melody/` | about 6 KB per minute | never removed |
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
   "enter": "start", "path": ["x00041", "x00055"],
   "end": {"how": "cross", "transition": "x00077"},
   "why": "The rise ends on the lightning strike of segment 0042."},
  {"id": "calm", "track": "t0033", "enter": "x00077",
   "end": {"how": "stop", "transition": "x00060"},
   "why": "Same theme, slower, once the storm has passed."},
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
| `at` | the segment of the text (`segment`: its `id` in the chapter's annotation) and its edge (`start` or `end`) where the cue starts; required, except on a cue that enters by a crossing, where it is refused |
| `lead_in_s` | optional: the music starts alone so many seconds before the first sentence (a **lead-in**, at most `intro_max_s`). Only on a cue at the start of the chapter's first spoken segment, and without `anchor` |
| `anchor` | optional: the instant `track_s` (seconds) of the track, at its `pass`-th passage (default 1), falls on `at`. Without it, the start of the cue falls on `at`. A start wanted before the first sentence becomes a lead-in |
| `enter` | `start` (the default): the track plays from its first sample; or the id of a kept `entry` of the track (it starts at its `to`); or the id of the `cross` the previous cue ends by |
| `path` | the kept `loop` and `jump` transitions of the track, in the order they are taken; empty (the default): the track plays in one piece |
| `cover_to` | optional: a segment and edge the music should last to |
| `end` | `how` the cue ends: `track_end` (the track ends by itself); `fade` (`fade_s`, more than 0, and `reason` required: a fade-out over the last `fade_s` seconds, in `shape`, `ramp` by default, a straight line; `linear`, `power` and `sqrt` also; optional `until_s`, more than 0: the instant of the track, in seconds, where the cue ends instead of at the track's end, faded over the `fade_s` seconds before it, nothing playing after); `stop` (`transition`: a kept `stop` of the track, where it ends); `cross` (`transition`: a kept `cross` of the track; the next cue of the list enters by it) |
| `gain_db` | optional: the cue's own cut, in dB (0 or less; default 0) |
| `relay` | optional: `true` when the cue follows the previous one on purpose, without a sentence between them |
| `reserved_use` | optional: what a track kept for special moments is used for here |
| `why` | required: the reason for the choice, in the agent's words |

**Transitions in a plan.** A plan only takes transitions of the register
(`music/transitions.json`) that you have heard and kept, and that still sound as heard (see The
sound heard, and its proof): what is rendered is what you heard. The route of a cue starts at
its entry's `to` (the first sample without one), plays up to each transition of its `path`'s
`from` (excluded) and goes on at its `to` (included), and ends before its stop's `from`, or at
the end of the track. A transition whose `from` is behind the position reached cannot be taken.
The same `loop` is taken at most `max_loop_repeats` times in a row: a longer return is better
than several short loops, and a cue is set in time by its start, not by loops. An anchor counts
the passages of the route: after a loop, the instant played again has a second passage.

**A crossing between two cues.** It joins two cues that follow each other in the list: the
first ends by it (`end: {"how": "cross", "transition": "x00077"}`), the second enters by it
(`"enter": "x00077"`), on its `to_track`. The second has no `at`, `anchor` nor `lead_in_s`: it
starts when the first reaches the splice. To have the crossing fall on an event of the text,
anchor the first cue on the instant of the splice. The two are a **chain**, rendered as one
music track; they overlap by the length of the crossing's fade, which is no `overlap`.

**The true ending.** To end earlier on the track's own ending, take a `jump` marked `to_ending`
in the `path`, then `end: {"how": "track_end"}`.

**Every music still playing at the end of a chapter gets its own end.** The rendering never ends
a cue by itself: music more than `outro_max_s` after the last sentence is an error of the plan
(`past_outro`), not a fade. Write the end you want:

- the last seconds of the music faded out: `end: {"how": "fade", "fade_s": 3, "reason": "…"}`
  (a straight-line fade, `ramp`, the default shape);
- ended in a fade at a chosen instant of the track (a chapter's cut, a song under the voice cut
  before its end): `end: {"how": "fade", "fade_s": 3, "until_s": 95, "reason": "…"}`;
- music that would run past `outro_max_s`, ended earlier: a kept `stop` of the track (`end.how
  = "stop"`), or a `jump` with `to_ending` in its `path` and then `track_end`;
- the track held until a later sentence, then faded out: loops in its `path` to last that long,
  `cover_to` on that sentence, and the `fade` end above.

**What refuses a chapter.** An error of the check (below) refuses the chapter before anything is
mixed; a chapter refused keeps the mix it had. A kept transition the chapter takes is checked
against the sound you heard when it is to verify (the decodings or the geometry changed since): a
sound that differs makes it to hear again (`transition_to_relisten`). That is a warning, not an
error: the transition is played as it is and the chapter is mixed, since one splice should not
stop a whole volume. The rendering compares each splice it lays once more, and a splice that does
not sound as heard is written as failed and said the same way. A transition kept without a sound
heard (a decision imported without it) has nothing to be compared with: it is played as it is,
and the check says so at each cue that takes it (`transition_to_verify`).
`fullcast music ask` proposes the transitions to hear again; the next rendering takes your answer.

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

### `fullcast music brief`

```
fullcast music brief VOLUME [CHAPTER ...] [--project FOLDER]
```

Writes what the planner agent reads for a volume, in `build/private/music/<volume>/`
(`build/private/music/vol03/`). It holds the text of the book and your words about the
tracks, so it lives in `build/private/`, which is never shown past the reading boundary; the
command prints only the folder and its numbers: chapters, tracks, batches. Each run removes
what the folder held and writes it again.

- `07.md`, the dossier of a chapter: every segment with its id, its voice, its text, its
  start and length (those of its take, as assembled; for a chapter not assembled yet,
  estimated from the length of its text, and marked so), the pauses of the voice of at least
  0.4 s between two takes (where music may start), the segments that do not open their take,
  your pinned choices for the chapter and the plan already written.
- `tracks.md`, the digest of the sheets: one entry per track id, never a title nor a file
  name. Its sheet, its length, its form (sections and their instants, the structure model's
  segments when there are some, key moment, `uniform`, mode of the analysis), its kept
  transitions (id, kind, instants, bars, grid) and those to hear again, where its group (the
  track and the tracks of the same recording) is already laid in this volume and the volumes
  before it, the `same_theme_as` pairs to propose as crosses by hand, and the tracks without
  a sheet. A sheet described by the AI is marked so. With `[plans] transitions = false`, the
  digest says that the plans take no transitions, and gives neither them nor the pairs.
- `batches.json`, `{"format": 1, "batches": [["01", "02"], ["03"]]}`: the chapters in batches
  of about an hour of voice, in order. The agent writes the plans one batch after the other,
  each seeing what the batches before it laid.

### `fullcast music pin`

```
fullcast music pin --volume VOLUME --chapter CHAPTER --segment SEGMENT --track TRACK [--note TEXT] [--project FOLDER]
```

Pins your own choice of a track for a scene: `track` laid on `segment`. A plan that does not
lay that track on that segment is refused. The chapter, the segment and the track must exist;
the pin is written to `music/pins.json` under the lock and the command prints its id and ids
only, never the note:

```json
{"format": 1, "pins": [{"id": "p001", "volume": "vol03", "chapter": "07", "segment": "0042",
  "track": "t0012", "note": "the storm, as I hear it", "date": "2026-12-21"}]}
```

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
| `cue_without_at` | error | a cue without `at`, unless it enters by a crossing |
| `anchor_pass_missing` | error | an anchor the track does not reach `pass` times (a second passage asked of a track played in one piece, or an instant past its end) |
| `plan_without_chapter` | warning | a plan for a chapter that is not a kept, annotated chapter of the volume: it is never mixed, and it is not checked further |
| `transition_unknown` | error | a transition not in the register |
| `transition_other_track` | error | a transition of another track (a crossing entered: one that does not lead to the cue's track) |
| `transition_not_kept` | error | a transition not `kept` |
| `transition_to_relisten` | warning | a kept transition that no longer sounds as heard (`failed`): played as it is, to hear again |
| `path_kind` | error | a `path` taking anything else than a `loop` or a `jump` |
| `path_impossible` | error | a transition leaving from behind the position reached (a stop included); an `until_s` past the end of the track, or not more than `fade_s` after the position reached |
| `loop_repeats` | error | the same `loop` taken more than `max_loop_repeats` times in a row |
| `enter_invalid` | error | an `enter` that is neither `start`, a kept `entry` of the track, nor the `cross` the previous cue ends by |
| `stop_invalid` | error | `end.how = "stop"` without a kept `stop` of the track |
| `cross_invalid` | error | `end.how = "cross"`: not a kept `cross` of the track, or the next cue does not enter by it on its `to_track` |
| `cross_entry_placed` | error | a cue entering by a crossing that has `at`, `anchor` or `lead_in_s` |
| `reopened_refused` | error | a transition heard again and refused: choose another one |
| `transition_to_verify` | warning | a kept transition to check against its sound heard (the decodings or the geometry changed): `fullcast music check --sounds` and the rendering do it |
| `transition_superseded` | warning | a transition heard again and kept at the same points: the plan is read as citing the new entry |
| `grid_degraded` | warning | a transition found on a degraded grid: its bars are unreliable |
| `answer_pending` | warning | an answer of the page on a transition the plan cites, or on one that hears it again, not filed yet in the register |

Rules of the sheets and of the pins, always (they do not keep a cue from being placed):

| Code | Level | What it refuses or says |
|---|---|---|
| `sung_not_whole` | error | a sung track (`vocals: sung`) laid otherwise than from its start, in one piece and ending by itself: `enter` other than `start`, a `path`, or an end by `stop` or `cross` (a fade only with its reason) |
| `reserved_unexplained` | error | a track reserved by its sheet (`reserved_for`) laid without `reserved_use` |
| `forbidden_arrival` | error | an entry or a transition of the `path` that arrives inside a range of the sheet's `forbidden_arrivals` |
| `backward_on_forward_only` | error | a transition of the `path` that goes back on a track whose sheet says `forward_only` |
| `pin_missing` | error | a choice the owner pinned (`fullcast music pin`) that the plan does not carry: no cue of the pinned track (its `same_as` group included) laid at the pinned segment, or whose `at` to `cover_to` holds it (a cue entering by a crossing counts from its chain's `at`) |
| `anchor_on_uniform` | warning | an anchor on a track its analysis says is `uniform`: nothing heard marks the instant |
| `vocals_unknown` | warning | a track laid whose sheet does not say whether it is sung (`vocals: unknown`); a track without a sheet is `sheet_missing` |
| `vocals_proposal_unread` | warning | a track whose sheet says `vocals: unknown` (or that has no sheet) while a proposal sung or not waits (`fullcast music analyze --vocals`) |

Timed rules: the chains that pass (a cue, or cues joined by crossings) are placed as the mix
will place them, on the chapter's voice.

| Code | Level | What it says |
|---|---|---|
| `overlap` | error | a cue wanted before the end of the previous one (with how far before) |
| `past_outro` | error | music more than `outro_max_s` after the last sentence: give the cue its end (see Plans of the chapters) |
| `gap_short` | warning | less than `min_gap_s` between two cues, without `relay` |
| `relaunch_soon` | warning | the same track started again less than `relaunch_pause_s` after it ended |
| `moved` | warning | a start moved more than `anchor_tolerance_s` from the one wanted (with the distance) |
| `intro_clamped` | warning | an anchor missed because the lead-in is bounded by `intro_max_s` |
| `sung_outside_voice` | error | a sung track more than half of whose length played falls outside the voice (before its first sentence or after its last): a song is never an interlude |
| `coverage_low` | warning | music under less than `coverage_warn_below` of the voice (the target is recalled); judged when every cue of the plan could be placed |
| `cover_to_short` | warning | the music of a cue's chain ends before its `cover_to` (with the seconds missing) |
| `mood_opposed` | warning | a computed hint to be heard, never an error: the music as placed sounds bright where the text is dark, or the reverse, for 20 s or more (see [Mood from the source](#mood-from-the-source)) |

The volume pass, after the chapters (`fullcast music render` asks it only of the chapters it
mixes):

| Code | Level | What it says |
|---|---|---|
| `repeated_in_volume` | warning | the same track, its `same_as` group included, laid in several chapters of the volume (the track ids and the chapters listed) |
| `mix_orphan` | warning | a mix in `build/chapters/<vol>/` without a source: neither a plan with cues nor a part of the bookends plan |
| `bookends_plan_missing` | error | `music/bookends.toml` has a part for the volume, and its bookends plan is not written: run `fullcast music bookends` |
| `bookends_plan_stale` | error | the bookends plan was made from other settings, other chapters of the text or other voices heard in them: run `fullcast music bookends` again; a bookend is never mixed from old settings |
| `bookend_chapter_taken` | error | a bookend's chapter number used by the book (a section, a text or an annotation the command did not write) |
| `bookend_not_unmerged` | error | a bookend chapter missing from `[engine] unmerged_chapters`: its lines would be read merged |
| `bookend_track_unknown` | error | the opening or ending track of the volume is not in the catalogue |
| `bookend_line_overflow` | error | a line of the opening or the ending ends past the end of its track, placed as the rendering places it: never cut |
| `early_start_impossible` | warning | the last chapter of the text, assembled and placed, leaves the ending no pause to start in early (its music still sounds there, or no pause is left): the ending starts after `ending_gap_s` (0 by default) |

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
| `sheet_not_heard` | warning | sheets described by the AI (`described_by`), once `[sheets] described_by` is `owner` again: yours to hear and describe |
| `analysis_stale` | warning | analyses that speak of another decoding than the one in place (or that can no longer be read): `fullcast music analyze` makes them again |
| `analysis_degraded` | warning | analyses made without the beats model (mode `degraded`): their bars are unreliable |

The warnings about single tracks (`decoded_missing`, `sheet_missing`, `sheet_not_heard`,
`analysis_stale`, `analysis_degraded`) come as one line per code, with their number and the path of
a file under `build/music/check/` that lists the track ids; errors come one line per fault.

**On the light path**, what only leads to descriptions or to transitions is not said. With
`[sheets] described_by = "ai"`: no `sheet_missing` (its list is still written, for the AI),
`vocals_unknown` nor `vocals_proposal_unread`. With `[plans] transitions = false`: no
`analysis_degraded` (bars only matter to transitions). Every other rule holds.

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

`fullcast music render vol03` mixes the chapters of `vol03` that have a plan with cues, and
its opening and ending (their part of the bookends plan); with
chapter numbers (`fullcast music render vol03 07 08`), those only. In order:

1. The plans are checked as by `fullcast music check`. An error stops everything before any
   chapter is mixed: its lines are printed, and the command to run again is given.
2. The tracks the plans cite are decoded where needed (see Decoding), and the plans checked
   again on the true instants; their warnings are printed.
3. One worker session checks the kept transitions the plans take that are to verify against
   the sounds you heard (a sound that differs is a warning, see Plans of the chapters),
   then mixes the chapters, one by one, in the book's order. A chapter whose mix carries its
   current print (below) is left as it is: `mix unchanged`.

It takes the volume lock of `fullcast produce`: it is refused while a `produce` of the same
volume runs. It asks for assembled chapters: a chapter with a plan but no voice yet is refused,
by its path. A stop or a pause asked in `build/control.json` is honoured between two chapters.
Past the reading boundary, it prints numbers, ids, codes and paths only.

**The print of a chapter** says whether its mix is still the one its inputs would make: the
digest of its plan, the settings that change a rendering, the versions of the rendering and of
the geometry, by size and time, the voice chapter, its timeline and the decodings of the
tracks it cites; and each transition the plan cites, with every entry that hears it again (its
state, when it was decided, its last check and its last failure). An answer of the page
submitted and not filed yet on one of them counts too (its request, and the size and time of
its `answer.json`): the step of `fullcast produce` files the answers, and without this it would
keep the old mix. Once filed, the answer leaves the print. A chapter assembled again, whose plan
changed, or whose transitions were decided again, is mixed again; the other chapters are not.

### The mix of a chapter

`build/chapters/vol03/07.mix.flac` is the chapter with its music: FLAC, stereo, 48 kHz, 16
bits. The voice chapter (`07.wav` and its timeline) is never changed. The worker writes
`07.mix.flac.part`; the tool renames it, then writes `07.mix.json`, so that a mix interrupted
halfway is never taken for a finished one. A `.part` left behind is removed before the chapter
is mixed again. Excerpts to listen to again are written to `build/music/relisten/vol03/07/`.

Voice and music are summed as they are: the music never gives way to the voice's peaks. Samples
past full scale are bounded when the file is written, and counted (`clipped:N`).

`07.mix.json` holds numbers, ids, digests and codes, never a text nor a title:

| Field | What |
|---|---|
| `format` | `1` |
| `volume`, `chapter` | `vol03`, `07` |
| `kind` | `chapter`; `opening` or `ending` for a bookend (see The mix of an opening or an ending) |
| `renderer`, `geometry` | the versions of the rendering and of the geometry |
| `audio`, `audio_size`, `audio_mtime_ns` | the name of the mix, its size and time: a mix whose file does not match is refused and mixed again |
| `rate`, `channels`, `samples`, `seconds` | `48000`, `2`, the length of the mix |
| `voice` | `audio_size`, `audio_mtime_ns`, `samples`, `rate` of the voice chapter read |
| `voice_offset` | the sample of the mix where the voice starts (the music's lead-in): an instant `t` of the voice is at `voice_offset + t × 48000` |
| `tail` | samples of music after the voice's end |
| `source` | `plan_sha256` (the plan's digest, `null` without a plan), `bookends_sha256` (the digest of the chapter's parts of the bookends plan; `null` for a chapter without one) |
| `settings_sha256` | the digest of the settings that change a rendering |
| `fingerprint` | the chapter's print when it was mixed |
| `cues` | per cue: `id`, `kind`, `chain`, `track`, `pcm_sha256`, `start_sample` and `end_sample` in the mix, `track_to` (the sample of the track reached at its end), `shift_s` (how far its start was moved), `path`, `gain_db`; for an `ending_start` cue, `end_gain_db` (the gain on the mix's last sample of music) |
| `coverage` | the share of the voice with music under it, from 0 to 1 |
| `warnings` | closed codes, `code:chain` (`gap_short:1`); `clipped:N` when N samples of voice and music summed passed full scale (bounded in the file) |

### The book

A volume whose chapters have no mix makes the mono book of today, byte for byte: same inputs,
same encoding, same loudness ([formats.md](formats.md), section 12). As soon as one chapter
has a mix that matches its voice chapter and its plan, the book is **stereo, 48 kHz**, AAC:

- a chapter with a mix enters by its mix, one without a music plan by its voice chapter; a
  chapter whose plan has no mix up to date stops the book: run the music step again, or produce
  with `--no-music`. A chapter's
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

## Bookends: opening, quote and ending

A volume can open on a track with a few lines announced over it, have a quote of its own as a
chapter apart, and end on a track with the credits said over it. You write which tracks and
which lines in `music/bookends.toml`; the tool never chooses a track for them.

### `music/bookends.toml`

```toml
format = 1

[credits]
lines = ["Written by Ada Example", "Voices made with fullcast"]
[credits.voices]              # one line per voice; only the voices heard in the volume are said
"Ilse" = "Ilse: Jane Sample"

[vol03]
voice = "narrator"
opening_chapter = "90"        # free chapter numbers, outside the sections of the book
quote_chapter = "91"          # only with `quote`
ending_chapter = "92"
opening_track = "t0150"
opening_vocal_free = [[0.0, 12.4]]        # passages without singing, in seconds
announce = ["The Mill on the Hill", "Volume three"]
quote = "No river runs twice past the same mill."
ending_track = "t0151"
ending_vocal_free = [[0.0, 8.0], [95.0, 110.2]]
ending_early_start_s = 12.0
titles = { opening = "Opening", quote = "Epigraph", ending = "Credits" }
```

- `format`: 1.
- `[credits] lines`: said first at the end of every volume, in this order.
- `[credits.voices]`: a voice of the annotations, and the line that credits it. Only the
  voices that say at least one segment in the text chapters of the volume are said, the most
  heard first; two voices with the same line give it once.
- `[credits] voices_per_line`: how many voices are said in one line, their credits joined by a
  space (1 or more, default 1).
- `[credits] voices_heading`: lines said just before the voices (default none; not said when no
  voice of the volume is credited). With a heading, the heading and the voices are **one
  block, never parted by the singing** of the ending.
- `[credits] closing_lines`: said after the voices (default none).
- One table per volume, named like its folder (`vol03`); a volume without one has no
  bookends, and nothing changes for it.
- `voice`: the voice that says every line of the bookends (default `narrator`).
- `opening_chapter`, `quote_chapter`, `ending_chapter`: the chapter numbers the bookends are
  written as. Each is optional; they must differ, and none may be a section of the book.
- `opening_track`, `ending_track`: the track ids (`music/library.json`) of the opening and the
  ending; each goes with its chapter.
- `opening_vocal_free`, `ending_vocal_free`: the passages of the track without singing,
  `[start, end]` in seconds, each start before its end.
- `announce`: the lines of the opening (default: the title of the work, then `Volume` and the
  volume's number; the title alone for a work of one book, `single_volume`).
- `quote`: one line, or a list of lines (the quote, the work, the author: one take each), said
  as a chapter of its own; it goes with `quote_chapter`.
- `credits_lines`, `credits_voices_heading`, `credits_closing_lines`: lists of lines that
  replace, for this volume only, `lines`, `voices_heading` and `closing_lines` of `[credits]`;
  an empty list says none. Without the key, `[credits]` stands.
- `ending_early_start_s`: how long before the end of the last text chapter the ending track may
  start (0, the default: never).
- `ending_gap_s`: the silence before the ending in the book, in seconds (0, the default: the
  ending follows the last chapter at once). Always 0 after an early start.
- `titles`: the chapter titles of the three bookends (defaults `Opening`, `Epigraph`,
  `Credits`).

An unknown key, a track missing from the catalogue or a wrong value is refused, every fault
named at once.

A file that uses it all, for an ending said in this order: the lines of the volume, the
heading, the voices three by three, the closing lines:

```toml
format = 1

[credits]
lines = ["Written by Ada Example.", "Voices made with fullcast."]
voices_heading = ["Narration by Joan Sample.", "The voices of the characters:"]
voices_per_line = 3
closing_lines = ["All the voices of this book are synthetic.", "An unofficial recording."]
[credits.voices]
"Ilse" = "Ilse, by Jane Sample."
"Odile" = "Odile, by Ann Sample."
"Bram" = "Bram, by John Sample."
"Miller" = "The miller, by Tom Sample."

[vol03]
quote_chapter = "91"
quote = ["No river runs twice past the same mill.", "The Book of Mills", "Ada Example."]
ending_chapter = "92"
ending_track = "t0151"
ending_vocal_free = [[0.0, 8.0], [30.0, 52.0], [95.0, 110.2]]
ending_gap_s = 1.5
credits_lines = ["You have been listening to volume three.", "Music by Max Sample."]
```

A line longer than the engine reads at once (220 characters in English or French) is cut at a
sentence end into several takes: keep `voices_per_line` small enough. A block stays whole even
then.

### `fullcast music bookends`

```
fullcast music bookends VOLUME [--force] [--project FOLDER]
```

Writes, for each bookend of the volume, an ordinary chapter: its text
(`text/<vol>/NN.txt`, one line said per paragraph), its annotation (`annotations/<vol>/NN.json`,
one segment per line, said by `voice`), and, when the volume has a `chapters.toml`, its kept
section there (`reason = "bookend"`). `fullcast check` and `fullcast produce` then read these
chapters like the others, one take per line.

- **It refuses a number the book already uses**: a section of `chapters.toml`, a chapter text
  or an annotation it did not write itself. Choose other numbers in `bookends.toml`.
- **It asks for the bookends to be read line by line.** Each one must be in
  `[engine] unmerged_chapters` of `project.toml`; when one is missing, the command stops and
  gives the exact line to put there. It never writes `project.toml`.
- **It never writes over a retouched bookend.** It keeps the digests of the text and the
  annotation it wrote for each bookend, in `music/plans/<vol>/bookends.written.json` (chapter
  numbers and digests only; it is not a plan, and deleting `build/` does not touch it). For
  each chapter:
  - as it was written, or missing: written again freely, no `--force` needed after a change of
    `bookends.toml`; a file already right keeps its bytes;
  - retouched, while `bookends.toml` still gives the lines it gave: **kept as it is**, and the
    command says so and goes on (a passage without singing or a title can change);
  - retouched, and `bookends.toml` now gives something else (or the file has no known digest and
    differs): the command stops, names each such file and writes nothing. `--force` writes over
    these chapters only: a chapter kept stays kept, and is said so, even with `--force`.

  To go back to what `bookends.toml` gives for a chapter kept, delete its text and its
  annotation, both, and run the command again.
- It writes nothing else: no sound, no mix. The screen shows chapter numbers and paths only.

### The bookends plan

Once the chapters are written, the command writes the volume's **bookends plan**,
`music/plans/vol03/bookends.json`. It is generated: nobody writes it by hand, and the command
writes it again each time (a plan already right keeps its bytes). A refusal of the chapters
writes no plan either.

```json
{"format": 1, "volume": "vol03", "from_sha256": "…",
 "parts": [
  {"chapter": "90", "kind": "opening", "track": "t0150", "vocal_free": [[0.0, 12.4]]},
  {"chapter": "92", "kind": "ending", "track": "t0151", "vocal_free": [[0.0, 8.0], [95.0, 110.2]],
   "together": [2, 4]},
  {"chapter": "24", "kind": "ending_start", "track": "t0151", "before_end_s": 12.0}]}
```

- `parts`: one per bookend with a track (`opening`, `ending`; the quote has none), and an
  `ending_start` only when `ending_early_start_s` is positive, on the last chapter of the text.
- `together`, on the ending, only with a `voices_heading` said: the first and last lines
  (counted from 0) of the heading and the voices, never parted by the singing. Lines past those
  of the chapter (you retouched it) are ignored; if you add or remove a line before them by
  hand, they no longer name the same lines.
- `from_sha256`: the digest of what the plan is made from: the volume's part of
  `bookends.toml`, `[credits]`, the list of the chapters of the text (the bookends left out, so
  writing them changes nothing) and the voices heard in them. Contents only, never a file's
  date: a project copied elsewhere keeps its plan. `ending_gap_s` changes no mix and is not
  counted.
- **Stale.** When the digest no longer matches (you changed `announce`, a credit line, a track,
  a chapter was added to the text, a voice now speaks in the volume), `fullcast music check`
  refuses it (`bookends_plan_stale`): run `fullcast music bookends` again.
- The **source** of a chapter's music is its plan with cues, its part of the bookends plan, or
  both (the last chapter of the text): the check, the chapter's print and the book all judge by
  it. A plan left behind after you removed the volume's part from `bookends.toml` is no source.

### The mix of an opening or an ending

`fullcast music render` (and the `music` step of `fullcast produce`) mixes the opening and the
ending chapters from their part of the bookends plan. The voice chapter is cut into its takes,
at the exact bounds of its timeline: one take per line, since the chapter is in
`unmerged_chapters`. Each line is then placed in the track:

- The track is played **whole**, from its first sample to its last, without a cut or a fade,
  and it **starts with the mix**: no silence and no line before the music. The mix is as long
  as the track.
- **Opening**: the lines go into the passages without singing of the intro
  (`opening_vocal_free`, those starting in the first 30 s; else the first passage), never
  before 1 s: each where a passage still holds it whole, after the pause the assembly left
  after the previous one, else 1 s into the next passage. When a line fits in none, the whole
  announcement is one block from 1 s into the first passage of the intro (1 s into the track
  when the first passage starts after 30 s), over the singing if need be: never at the end of
  the song.
- **Ending**: each credit line, in order, goes into the first passage without singing
  (`ending_vocal_free`) still free that holds it whole with 0.5 s to spare on each side, never
  before 2 s into the track; the last passage is kept for the lines left over, as one block
  that ends 0.5 s before that passage's end (over the singing before it if it must, never an
  empty instrumental gap), never before the previous line. The lines held
  `together` go whole into one passage; when none left holds them all, they join that last
  block. A line that ends past the end of
  the track is an error of the check (`bookend_line_overflow`), never a cut: shorten the lines
  or give more passages.
- **Level**: the music, measured on both channels, is brought to the loudness all the takes of
  the volume are brought to (−22 LUFS: a constant, so that a bookend's mix depends on no other
  chapter), plus `bookend_level_lu`. It is lowered by `bookend_duck_db` from 0.3 s before each
  line to 0.2 s after it, with ramps of 0.5 s. Each line is copied as it is into both channels;
  voice and music are summed as they are, as in the mix of a chapter: the music never gives way to
  the voice's peaks, and samples past full scale are bounded when the file is written and counted
  (`clipped:N`).

Its `CC.mix.json` has `kind` `opening` or `ending`, `voice_offset` `0`, one cue (the track, its
constant gain in `gain_db`) and a warning `line_on_song:N` for each line N that a passage
without singing does not hold, on a sung track (its sheet says `sung`). Excerpts to listen to
again start 5 s before each line. The quote chapter has no part: it is mixed only if a plan of
its own gives it music.

### The early start of the ending

With a positive `ending_early_start_s`, the ending's track may start under the last lines of
the **last chapter of the text**, whether that chapter has a plan of its own or not (its
`ending_start` part of the bookends plan is enough to mix it).

- **Where**: in the pause of the voice (0.4 s or longer) nearest to the end of the last take
  less `ending_early_start_s`, at the level of a track under the voice (as a cue of the
  chapter: levelled, `under_voice_lu`, lifted in the pauses). The chapter's mix ends with its
  voice: the track plays to that end, and `outro_max_s` does not apply to it.
- **Condition**: no music of the chapter's own plan sounds after that start less `min_gap_s`
  (the start moves to a later pause if one is left), and at least 5 s of the chapter are left
  over it. Otherwise there is no early start, said by the warning `early_start_impossible` (in
  the check once the chapter is assembled, and in the chapter's `CC.mix.json`): the ending
  starts from its beginning, after `ending_gap_s`.
- The mix of the last chapter has a cue of `kind` `ending_start`: its `track_to` is the
  sample of the track reached at the end of the mix, its `end_gain_db` the gain, in dB, on the
  last sample of music.
- The **ending** then goes on from there: its mix starts at that sample of the track, at that
  gain, and rises to the level of a bookend over its first second; its lines are placed from
  that sample on. The two mixes put end to end play the track once, without a gap or a
  repetition, and the book puts **no gap** between the two chapters (`ending_gap_s` otherwise).
- The ending's print counts where the last chapter left the track (`track_to` and
  `end_gain_db`, contents, never a date): the ending is mixed again when that mix changes.
  `fullcast music render` mixes the last chapter before the ending; asked for the ending alone,
  it mixes the last chapter first when its mix is not fresh.

### The book with its bookends

- **With music** (the `mix` mode): the book is the opening, the quote, the chapters of the
  text, then the ending, whatever their numbers; their marks carry the `titles` of
  `bookends.toml`. A volume where only the bookends have music is stereo: their mixes are
  inputs of the book like those of a plan. The gap before each chapter is two seconds; before
  the ending it is `ending_gap_s` (0 by default), and always **none** when the ending went on
  from the last chapter (its early start took place). A book made when that gap was always two
  seconds, without an early start, is encoded once more; nothing is mixed again. The gain is measured on the chapters of the text alone, as without music: never on
  the voice of a bookend.
- **Without music** (`--no-music`, or no source in the volume): the book is the chapters of
  the text only. The three chapters `bookends.toml` names for the volume (opening, **quote
  included**, ending) are left out, and the summary says so: an announcement is never read
  without its music. Their takes stay generated and assembled.
- A stale bookends plan makes the `music` step run again, and its check refuses it.
- A volume without a part in `bookends.toml` makes the book it made before, to the byte.

## `fullcast music recognize`

`fullcast music recognize series-s1` finds which tracks of the catalogue are heard in the
media items of the media source `series-s1` (see [media](media.md)), and when; with media item codes
(`fullcast music recognize series-s1 e03 e04`), those only. In order:

1. The tracks of the catalogue that have no fingerprint yet are fingerprinted, by passing
   copies where needed (as by `fullcast music add`): `build/music/fingerprints/t0012.npy`. A
   track fingerprinted once is not fingerprinted again.
2. Each media item's track without voices (music and effects, made by `fullcast media prepare`) is
   searched for those fingerprints, by sliding windows; the windows of one track at one offset
   that follow each other make one passage. A media item whose track without voices is missing
   or out of date is skipped, and the command to prepare it is printed.

It prints one line per media item: its code, the number of passages and their minutes. Nothing
else, past the reading boundary or not: no title, no file name, no worker's error text (an
error shows its code only).

### Two passes, and why the tolerant one is heard

The pass above is the **strict** one: in each window of 8 seconds (every 4 seconds) it keeps
the one track that stands out, from 15 agreeing hashes. Its passages are uses of the track.
A track kept low under the dialogue, or covered by another, gets lost in it.

`--tolerant` runs the **tolerant** pass instead: in each window, every track with 6 agreeing
hashes or more, each at its best offset; a passage is kept only when the same track comes
back at the same offset (within a second) in the windows that follow, two windows at least,
since chance does not keep one offset from a window to the next. `--tolerant --full-mix`
searches the media item's whole track (voices and effects included) instead of the track
without voices, for sung tracks that the removal of the voices wipes out; a media item whose
whole track was not kept by `fullcast media prepare` is skipped, with the command to run.

A tolerant passage that overlaps in time a strict passage already found in the media item, even
partly, is left out whatever its track, so run the strict pass first. One with fewer than 10
votes is left out too, and the line of each media item says how many went for each reason.

A tolerant passage is a **hint, never a use**: two tracks that share a few chords can agree by
chance. `fullcast music recognize series-s1 --confirm` first files the answers already given,
then makes one `listen` request per media item (see [the page](../../docs/developing/local-page.md)) whose tolerant
passages wait: per passage, two sounds to hear, the media item's passage and the track's at its
offset, a few facts (codes, ids, times, votes) and one defect to tick, `not this track`. A
passage answered without it is confirmed, with it refused; a skipped one is asked again by the
next `--confirm`. A request of a media item past the reading boundary is anonymous. The sounds
are cut under `build/music/sources/<source>/listen/` and removed once copied under their
request. Only the strict passages and the confirmed tolerant ones are uses.

No pass loses your answers: a pass replaces only its own passages (the tolerant pass, those of
the same track it read); a passage found again keeps its answer, and a passage you answered
that is no longer found is kept as it is. Requests and their answers are never removed.

### The cues of a media item

`build/music/sources/series-s1/e03.cues.json`:

| Key | Holds |
|---|---|
| `format` | `1` |
| `source`, `media_item` | `series-s1`, `e03` |
| `cues` | per passage: `start` and `end` in seconds of the media item, `track` (its id), `track_offset` (where in the track the passage starts, in seconds), `votes` (how many hashes agree), `pass` (`strict` or `tolerant`), `band` (`rest`: the track without voices, or `full_mix`), `confirmed` (`null`: not heard by you yet, `true` or `false` once you answered), and for a passage asked, its `request` and `item` |

No text and no title: it is written for a hidden media item as for any other.

### Uses seen in a video source

A use is a passage of the strict pass, or a tolerant one you confirmed by ear; a tolerant
passage not confirmed is never one. After each pass, and after `--confirm` files your answers,
each media item attached to a volume gets its **context**:
`build/private/music/sources/series-s1/e03.md`, every use of the media item (track id, instants,
where in the track it starts, `track_from`) with the subtitle lines said during it and in the
5 seconds before and after it, who speaks, the share of speech, the exclamations and the
questions. It holds the text of the work, hence `build/private/`; nothing prints it. The
loudness of the passage is not measured: the agent judges the intensity from the lines. An
media item attached to no volume gets no context.

The `cue-describer` agent of the plugin reads the context of one media item and writes, for each
track met, `music/usage/t0012.json`; no command writes it. An existing file is read and only
the uses of that media item are replaced.

| Key | Holds |
|---|---|
| `format` | `1` |
| `track` | the track's id, as in the file's name |
| `uses` | per use: `volume` (its media item's), `source`, `media_item`, `start` and `end` (seconds of the media item), `track_from` (seconds of the track), `scene_kind`, `mood`, `intensity` (`low`, `medium`, `high`), `fight` (`true` or `false`), `who` (a list of names), `summary`, `confidence` (`high`, `medium`, `low`) |

An unknown key or a missing one is refused, named by its place, never by its value. These
files hold the story, of volumes not read too: they stay in `music/` like the annotations, and
no command and no page shows their text. `fullcast music brief <vol>` cites in `tracks.md`
(under `build/private/`) the uses of each track whose volume is `<vol>` or one before it,
never a later one, as `[source] follow` of `music/music.toml` says: `never` none,
`key_scenes` (the default) those of `high` confidence, `always` all.

### Scenes of a source linked to the text

When the project has a media base (a media item with an up-to-date track without voices),
`fullcast music brief <vol>` first links each use of a media item admitted for `<vol>` to the
text of `<vol>` and writes `music/scenes.json`. The link is a **proposal**, a candidate found
by the likeness of words, never a finding. It reads what is **said in the language of the
book** around the use: the subtitle lines of role `dub_text` when the source has them, else
the timed words heard on the dub, gathered in phrases (a sentence end or a silence of a
second ends one). A subtitle track of role `speakers` alone is never read for its text: it
may be another version's. A media item whose language is not the project's is not linked, nor
one not admitted for the volume.

Words are compared lowercased, letters only, of three letters or more, without the short
common words of the project's language (its `stop_words`; none for a language without a
list). The likeness of a line to a paragraph is the share of the line's words the paragraph
has. Each line said from half a second before the use to its end finds its closest paragraph
in each chapter; in the chapter where the lines resemble best, the paragraphs found (within
15 of their median) make the scene, from the first segment of the first to the last segment
of the last. Its `confidence` is the share of all the words said that those paragraphs hold:
no scene is kept under `LINK_MIN` = 0.5, a provisional value to measure on a real work.
Nor is a use linked when fewer than `WORDS_MIN` = 6 distinct compared words are said around it
(none at all included): on a handful of words the likeness is high by chance. This value is
provisional too: on one real media item, 11 of the 21 uses that reached 0.5 were compared on 1 to 3
words, and the chapters found were scattered over the volume. The brief prints how many uses were
left without a scene for that reason.
Then, as the tool this one replaces did, each line gets the closest paragraph among the
scene's and 15 around them, kept from a likeness of 0.34: an anchor, the instant of the track
played then (`track_from` + the line's start - the use's start) and the first segment of that
paragraph.

| Key | Holds |
|---|---|
| `format` | `1` |
| `scenes` | per scene: `source`, `media_item`, `start` and `end` (seconds of the media item), `track`, `track_from` (seconds of the track), `volume`, `chapter`, `from_segment`, `to_segment`, `confidence` (0 to 1), `anchors` (each `track_s`, `segment`, `score`) |

Linking again replaces the tool's scenes of that volume only: a scene of another volume is
never removed, and an entry holding a key the tool does not write (yours: a note, a choice)
is kept as it is. Such a scene of yours, whatever its volume, stands for every use of the same
`source` and `media_item` whose time span overlaps its own (`start` to `end`) and whose track is
its `track` or another copy of the same recording (`same_as`, the sheets included): no scene is
proposed for such a use. An entry of yours without `start`, `end` or `track` stands only for the
use of the same source, media item, start, track and volume. The digest `tracks.md` cites the scenes of `<vol>`
under their track, as `[source] follow` says: `never` none, `key_scenes` those of a
`confidence` of 0.75 or more (provisional too), `always` all; never a later volume's. No
command prints the file's content (the brief prints how many scenes were linked, and how many
uses had too few words) and no page shows it.

## Transition requests

A loop, a jump, an entry, a stop or a crossing enters a plan only once you have heard it and
kept it. You hear it in the Requests or the Tracks view of the local page ([ui.md](../../docs/developing/local-page.md)), through a
request of kind `transition` ([formats.md](formats.md), section 13): one item per transition,
each with one listening sound, the splices marked on its player, two answers (keep, refuse)
and a remark; the defects heard are offered only once you refuse it, and are optional (a kept
transition carries none). `k` keeps and `r` refuses the transition whose item holds the focus
(outside a text field, in those two views only), and the next transition comes into view.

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
shows a track's title only if you named its id in `[titles] shown` of `music/music.toml`,
or every title if you wrote `shown = "all"` there (your decision: no agent writes it); any
other track shows as its id (`t0012`). The error text of the worker, which may hold a path,
then shows only for those tracks too; the others show its code only (`missing_file`,
`failed`). The page follows the same rule, applied each time it shows a request: a transition
request holds only ids, and the page names its track by the label the rule gives then.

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
from an automatic label, unless you chose `[sheets] described_by = "ai"`; the sheet is then
marked `"described_by": "ai"`, and the first words of yours replace it. No command writes, repairs
or removes a sheet; `fullcast music check` reports a sheet it cannot read (`sheet_invalid`) and
leaves it as it is. A track without a sheet reads as an empty one. A JSON object, `format` `1`,
every other field optional:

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
| `described_by` | `owner` (the default), or `ai`: written from measures and labels, not heard by you |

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
fullcast music analyze --all --vocals  # sung or not: proposals only
fullcast music analyze --all --instruments  # instruments heard, close tracks
fullcast music analyze --all --variants  # the same melody in other tracks
```

With `--vocals` the command proposes, for each track, whether it is sung. The track's decoding
is split whole into a voice and a rest by the separator of the engine image (with the GPU),
then the worker compares the level of the voice with the track's on frames of 0.25 s: a frame is
sung when the voice is within 12 dB of the track on that frame and within 30 dB of the track's
loudest frame. A track is proposed sung when more than 5 % of its frames are (`SUNG_SHARE`, a
provisional threshold), and the runs of 2 seconds or more without singing, on that 0.25 s grid,
are its passages without singing. The proposal is
`build/music/vocals/<track>.json` (`{"format": 1, "track", "pcm_sha256", "sung", "voice_share",
"vocal_free": [[from_s, to_s], ...], "words": {"count", "language"}}`), made again only when the
decoding changes.

The separated voice of each track proposed sung is then transcribed, to count the words heard on
it (`words`: the number Whisper gives a probability of 0.5 or more, and the language it
detected). Only the number is kept: the words are never written nor printed. A track whose
transcription fails keeps its proposal without `words`, which the next `--vocals` measures
again, as it does a sung proposal made before the words were counted. The separated sounds go
under `build/music/vocals/tmp/` and are removed after. It is a
**proposal**: nothing is written in a sheet nor in `bookends.toml`; you copy what you keep
(`vocals` in the sheet, `opening_vocal_free`/`ending_vocal_free` in `bookends.toml`).
`fullcast music check` warns `vocals_proposal_unread` while a sheet
says `vocals: unknown` (or there is no sheet) and a proposal waits; `fullcast music show`
gives it among the computed hints.

With `--instruments` the command hears each track with a model trained on AudioSet (`MIT/ast-finetuned-audioset-10-10-0.4593`,
with the GPU; 346 MB, downloaded at its first use: see [install](../../docs/developing/engine.md), section 5). The
decoding is read at 16 kHz mono in windows of 10 seconds every 5 seconds (a window under 3
seconds or silent is left out; a shorter track has one window). Each window gives a print (the
mean of the model's last hidden states) and a probability for each AudioSet class. Written under
`build/music/prints/`: `<track>.npy`, the windows' prints, and `<track>.json` (`{"format": 1,
"track", "pcm_sha256", "model": {"name", "revision"}, "instruments": [[class, mean
probability]...], "print": [768 numbers], "starts": [s...]}`): the three instruments of highest
mean probability, from 0.05 (fewer if fewer), and the mean print. A silent track has none of
either. A track is heard again only when its decoding or the model changes. It cannot run with
`--no-gpu`, and an image built before the model says to rebuild it. `--vocals` and
`--instruments` together run both passes. Like `--vocals`, this pass replaces the form's: run
`analyze` without them for the form.

With `--variants` the command seeks the same melody in two tracks: another arrangement (other
key, other instruments, another moment of the track), which the fingerprints and the twins
miss. It runs in the worker without any model or GPU, so also with `--no-gpu`. The melody of a
track is its chroma (CENS, two frames a second), centred on the track's own mean: what is left
is how the harmony moves, not the chords many tracks share. For each of the 12 transpositions,
only passages of 8 seconds or more that follow each other in both tracks count (cosine over
0.7); the score of a pair is the smaller of the shares of the two tracks so covered, in its
best transposition, and a pair is kept from 0.3 (`VARIANT_MIN`; on the music it was set on, a
true pair measured 0.46 and unrelated ones 0.16 at most). Each melody is kept in
`build/music/melody/<track>.npy`, with `<track>.json` naming its decoding, so a track is read
once; each track asked is compared with the tracks already sought and the others asked, each
pair once, and written as soon as it is done: a stopped run goes on where it was. Comparing
takes about 7 ms per pair of 4-minute tracks: about 5 minutes for a library of 300, besides
reading each track once. It combines with `--vocals` and `--instruments`, and like them it
replaces the form's pass.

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
in this engine image: rebuild the image (docs/developing/engine.md, section 4)", and goes on `degraded`.
Any other failure of the model (its weights neither in the model cache nor downloadable, a
file that is not the pinned one) stops the command on the worker's line, before any analysis
is written: run it again once that is fixed, or with `--no-gpu`. The first use downloads the
model's weights (one file of about 81 MB) into the model cache, checked against their pinned
checksum. A model that finds no beat at all in a track counts as no model for it: `degraded`.

**The structure model (optional).** An engine with its optional structure layer (`fullcast engine
install --structure-model` on Windows, a build argument of the Docker image:
docs/developing/engine.md, section 4) holds a second model, All-In-One (`harmonix-all`), which gives a
track's beats, downbeats and labelled segments. With the GPU, `analyze` asks it first; its
answer is kept in `build/music/structure/<track>.json` (`{"format": 1, "track",
"pcm_sha256", "model": {"name", "revision"}, "bpm", "beats", "downbeats", "segments":
[{"start", "end", "label"}]}`, samples of the decoding; it serves only the decoding whose
`pcm_sha256` it carries). Then the analysis takes from it the whole grid (tempo, beats and
downbeats: mode `full`, and the beats model is not run) and its segments, unless the sheet has
a `grid`, which still wins: the segments are then put on your grid's downbeats. With an image
built without the layer nothing else changes: the beats model gives the bars, the analysis has
no segments, and a count says how many tracks are without segments and how to build the
image. An analysis made without segments is made again by the first `analyze` with the GPU
that finds the layer; an analysis with segments is never replaced by one without them (without
the GPU, or with an image without the layer, it is left as it is, and counted). Without the
layer, each `analyze` with the GPU asks the worker once for the structure model of the tracks
without segments; an image without it answers at once. Two passes of the structure model on
the same track may differ very slightly: the separation it starts with shifts the sound by a
random amount, as its package does by default.

### The hints of a track

`fullcast music analyze`, with or without `--vocals`, `--instruments` or `--variants`, ends with
what can be measured of the tracks asked without any other model, written to
`build/music/hints/<track>.json`, then one line of counts. They are leads to check by ear, never
findings: nothing is written under `music/`, and no sheet is made or changed.

```json
{"format": 1, "track": "t0012", "pcm_sha256": "...",
 "energy": {"lufs": -17.4, "attacks_per_s": 2.3},
 "sung": {"probable": true, "voice_share": 0.41, "words": 37, "language": "en"},
 "instruments": [["Piano", 0.41], ["Violin, fiddle", 0.22]],
 "twins": [{"track": "t0031", "correlation": 0.93}],
 "variants": [{"track": "t0031", "score": 0.46, "transposition": 3, "at_s": 12.0,
               "other_at_s": 40.0}]}
```

- **`energy`**: how strong the track is: its integrated loudness in LUFS (ITU-R BS.1770; null
  for silence) and its attacks per second.
- **`sung`**: from the proposal of `--vocals` for the same decoding, null without one.
  `probable` is true for a track proposed sung on whose voice 5 words or more are heard (a
  provisional threshold: a few words are invented on music alone), false for one not proposed
  sung or with fewer words, and null while the words of a sung one are not counted.
- **`instruments`**: from the prints of `--instruments` for the same decoding, null without them.
- **`twins`**: the tracks whose first minute has a chroma correlating at 0.9 or more, whatever
  their lengths: perhaps the same melody. Null while the track has no chroma (`music add` makes
  it). The pair is written on both sides.
- **`variants`**: the tracks holding the same melody, from `--variants`; null until then, and
  again after a new decoding of the track. `transposition` is how many semitones, from -5 to 6,
  the other track is above this one; `at_s` and `other_at_s` are where the longest common
  passage starts in this track and in the other, in seconds. The pair is written on both sides.

**The open pairs.** The file keeps the raw measures; what is still to hear is composed from them
when read, for twins and variants alike:

- A pair is between recordings: the tracks of one recording (`same_as`, in the library or in a
  sheet) count once, with the best score (correlation for twins), the smallest id on a tie. The
  track's own recording is never listed.
- A pair you already spoke of in either sheet (`same_theme_as`, `same_as`, `excerpt_of`,
  `distinct_from`), about any copy on either side, is closed for all of them.
- `fullcast music show` lists the five best, then says how many others there are and from which
  measure (`and 23 more from 0.30`), and how many of those are to ask.
- Every twin is to ask. A variant is to ask only from a score of 0.6 (`VARIANT_ASK`, a
  provisional value), and `show` marks it `to ask`; under it, it is a lead to read, never asked
  one by one.

A track is measured again (in the worker, without the GPU) only when it has no hints, its
decoding changed, or its chroma was made since; `sung` and `instruments` are composed again at
each run. A track that is not decoded is skipped: the hints alone decode nothing. A track that
cannot be measured is said, and its analysis stays.

**Close tracks.** Once tracks are heard with `--instruments`, `fullcast music show` gives the
five whose print is closest (cosine), computed when read: each print is first centred on the
mean of all the stored ones, without which everything looks alike. Only prints of the current
decoding and model count, under three of them there is no neighbour, and tracks of the same
recording group or pairs a sheet calls `distinct_from` are left out. A close track is a lead
for replacing a track or describing it, never a question to answer.

#### Mood from the source

Where `music/scenes.json` says in which scenes of a video source your tracks play, `analyze`
(any pass) learns the mood of tracks from the text of those scenes, for every track that
`--instruments` has heard. The scenes are linked by `fullcast music brief`: run an analyze pass again after it.

- The annotation's families make seven groups: joy, tenderness, calm, solemn, sadness, fear
  (with worry), tension (with anger); surprise counts for none. The emotion of a passage is the
  length of each spoken segment's text in its group, calm (the narration's default) counting
  0.3.
- A scene's emotion goes to the 10 s windows of its track whose centre lies in the passage
  played. Every window then takes the mean of its 15 nearest such windows, by the prints of
  `--instruments`, so that a track no scene holds gets the mood of what it sounds like.
- Joy and tenderness count as bright, sadness, fear and tension as dark, calm and solemn as
  neither. `fullcast music check` looks at the music of a plan every 5 s, returns included,
  against the text spoken within 15 s around, and warns `mood_opposed` when they oppose each
  other for 20 s or more.

Only scenes of volumes read are learned from. The result, `build/music/moods.json` (numbers and
track ids), is made again only when the scenes used, their annotation or the prints changed,
and removed when nothing is left to learn from. Without scenes or without prints there is no
mood and no warning. It is a lead: the plan changes only on your word, by a pin or your sheet.
Past the reading boundary the warning says only that one waits for the cue; the detail is in
`build/private/`.

**Who sees them.** The hints are for you: `fullcast music show` gives them, and the
`prepare-music` skill may cite them as what the tool measures, to be confirmed by ear.
`fullcast music brief` holds none, and the `music-planner` agent is told not to read them: a
plan stands on your words.

**Deciding a pair.** For an open twin or variant the skill makes one item of a `choice` request
([formats](formats.md), section 13), one per pair whatever the measure: 30 s of each track (for
a variant from where the common passage starts, else the first ones), and the answer
`same_theme`, `same_recording` or `different`. Only your submitted answer is written in a sheet,
by the agent: `same_theme_as`, `same_as`, or `distinct_from`, which keeps a refused pair: it is no
longer open, and never asked again. It goes in one sheet of the pair: the one that exists, else
a new one for the first track, holding only `format` and that answer, even for a track you set
aside without a description. A skipped item writes nothing. The same goes for `vocals`:
for a track heard as sung whose sheet says nothing of it, you answer `none`, `sung` or `choir`.
No command writes a sheet.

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
| `segments` | only with the structure model: `{start, end, label}`, in the order of the track; `label` one of the model's fixed words `start`, `end`, `intro`, `outro`, `break`, `bridge`, `inst`, `solo`, `verse`, `chorus`; each bound between two segments is on the nearest downbeat of the analysis when one lies within 0.6 s (the first start and the last end stay where the model put them). Absent from analyses made without the structure model, and from those written before it |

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
command gives that file's path. Last, the segments of the structure model, each with its start
and end and their bars, its length in seconds and its label; without them, a line says the
analysis was made without the structure model.

After the form comes a block headed `computed hints, to be heard:` (see [The hints of a
track](#the-hints-of-a-track)), ids and numbers only, so shown past the reading boundary too:
the energy (loudness, attacks per second); whether it is sung (`probably sung`, `a voice but few
words (a choir?)`, `not sung`, or a voice whose words are not counted, with the share of voice,
the number of words and the language), left out once the sheet says `vocals`; its passages
without singing, shown whatever the sheet says (bookends need them); and its open twins, each
with its likeness, or `none`; then `same melody: t0031 (0.72, 3 semitones higher, at 12 s here
and 40 s there, to ask), ...` (or `none`, or how to measure it), both as [the open
pairs](#the-hints-of-a-track); then what `--instruments` heard
(`instruments: Piano 41%; Violin, fiddle 22%`, or `none heard`) and the close tracks (`sounds
close to: t0031 (0.82), ...`, or `none`), or one line naming `fullcast music analyze <track>
--instruments` for a track never heard; then, when a mood was learned (see [Mood from the
source](#mood-from-the-source)), `mood: joy 0-45 s, tension 45-120 s (learned from 3 passages of
the source)`, the strongest group in time. What a proposal of `--vocals` says shows even for a
track without hints; a measure of another decoding is not shown. Without hints, a line names
`fullcast music analyze <track>`. Last come its transitions.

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
fades 5 ms `sqrt`, an entry 30 ms `ramp`, a stop is a cut on its silence, a crossing 1 s
`sqrt` (the curves the owner's practice was heard with). `--to-ending` marks a jump that leads to the real end of the track; `--to-track`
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

### `fullcast music candidates`

```
fullcast music candidates t0012 t0013
fullcast music candidates t0012 --again
```

Proposes the transitions the form of each track gives (see The form of a track), in the
worker, without the GPU; it decodes a track first when needed, and a track without an analysis
of its decoding in place is said and left (run `fullcast music analyze` first). Every
candidate comes from the structure of the track, never from a likeness of sound looked for
beat by beat, and enters the register as `proposed`, with its origin, to be heard like the
others:

- `sections`: a loop over a whole stable section of 8 to 60 s, on its downbeats (an ambient
  intro with a 0.75 s fade); the return from the start of the final part to the first
  section; two jumps from section ends to the start of the final part (`to_ending`); up to
  three entries at section starts (a 30 ms fade-in);
- `repeats`: a loop over a real repeat of the analysis; two repeats in a row of the same
  length give the whole loop, proposed first; one pair per repeat, the eight best (a 10 ms
  fade);
- `silence`: a stop where a real silence starts (no fade), at most eight spread over the
  track; a splice from a silence to an attack at the same place in the bar under the same
  tempo (within 3 %), left and taken up 40 ms before the attacks, the eight best; the first
  attack after the opening silence counts as an arrival.

- `structure`: when the analysis carries the `segments` of the structure model, they take the
  place of the sections above, as the owner's earlier practice used them: every segment but
  `start`; a loop over each segment of 8 to 60 s except `end` and `break` (the `intro` with a
  0.75 s fade), so that one loop ends where the next starts; the return from the start of the
  final part (`end` or `outro`) to the first segment; two jumps to the final part; three
  entries. Their points are the segments' downbeats as they are; the rules of the form below
  do not apply to them (the owner's ear decides), the sheet's bans and the register do.

Loops and jumps cut in 5 ms, 0.75 s on a track without downbeats. Splices are written as the
owner's earlier practice made them heard: the `k` samples before the departure mixed with the
first `k` of the arrival, in `sqrt` (a cut, a long fade) or `ramp` (an entry, a repeat, a
silence) (see Fade shapes of a change); the arrival is taken up 12 ms before its real attack,
the departure moved with it so that the length played is kept.

Never proposed: a crossing (propose a pair the sheets say are of one family by hand, with
`fullcast music propose`); a departure or an arrival more than a beat from an articulation (a
section or phrase start, or a novelty of 0.3 or more; a silence's edges for the `silence`
candidates; a stop is free of it); a point in a rising section, an arrival inside the intro;
an arrival in the sheet's `forbidden_arrivals`; any going back on a `forward_only` track; a
loop inside a kept loop; anything within 20 ms of an entry of the register, for the track or a
track of the same sound, whatever its state and its fade: a refusal never comes back. `bars`
is reported, even or odd, never a filter; `grid` is the analysis's mode (`degraded` on a track
whose analysis is).

A track is passed once per decoding and analysis: `build/music/candidates.json` keeps what each
was passed under (`{"format": 1, "tracks": {id: {"pcm_sha256", "analysis_sha256"}}}`, made
again without loss), and a track is passed again only when one of them changed, or with
`--again`. One line per track passed with the number of candidates added, one count line per
worker error code, and a total; track ids and numbers only. A track poor in candidates is
completed by hand with `fullcast music propose`, from the articulations `fullcast music show`
lists.

#### Edits of a source

When the project has a video source with media items prepared (see Uses seen in a video source),
`fullcast music candidates` also offers, for the tracks named, the edits the adaptation makes
with them, origin `source`. They are read from the uses of each media item (the strict passages
and the tolerant ones confirmed by ear, `recognize.usages`), the tracks of one recording
(`same_as`, a sheet's `same_as`) taken as one:

- a `loop` or a `jump`: the same track goes on, within 1.5 s, more than 3 s back or forward of
  where it was;
- an `entry`: a track starts more than 3 s into itself, not right after another playing of it.

Two different tracks in a row are never an edit (crossings are proposed by hand), and an early
stop is not offered (a fade is not a real end: the owner refused them). Each edit is measured
in the worker (`music_align`, without the GPU) on the media item's track without voices: log-mel
spectra at 16 kHz, frames of 20 ms; the offset of each side refined within 2 s; the instant of
the change taken where it explains the media item best; each point moved to the nearest beat
within 0.15 s. The edit is confirmed when both sides align (a likeness of 0.5 or more) and the
media item proves it: after the change it sounds more like the track at its arrival than like the
track going on, by 0.08 at least, and the other way round before (an entry: the track there
after, not before). Aligned but not proven is reported `ambiguous` (a repeated section taken
for a jump). A confirmed edit is written as the other candidates are (5 ms cut, arrival 12 ms
before its attack, the length played kept; an entry with its 30 ms fade-in). It keeps the rules
that protect the register and your choices (forbidden arrivals, a track that only goes forward,
kept loops, what the register already holds), not the rules of the form: it is proposed as the
source made it, and whether its points fall on an articulation is a fact shown when you listen.
A confirmed edit those rules leave out is counted on the source's line. One edit seen in several
media items, its points within 1 s, is offered once. Nothing is kept between runs: every edit is
measured again, and the register leaves out what it holds.

What a confirmation is worth: the source does play the track up to about the departure, then
from about the arrival; the edit exists in the source, it is not a false match of the
fingerprints. It does not say that the splice sounds right outside the media item (a line, a
noise or a fade of the source may cover it); the points are known to 20 ms, then set on a beat
and the attack; the fade is ours; and the track's file may not be the source's edition. It is
not a proof by ear: the candidate enters the register as `proposed` and the owner hears it as
any other, keeps it or refuses it; a refusal never comes back. On a key scene of the adaptation,
the music of the source, in its order, in one piece, with its course, is what the owner wants:
these candidates serve there, and none is laid before the owner heard it.

Lines carry media item codes, track ids and numbers only: the media items without their track
without voices, the edits found, confirmed and ambiguous, one count per worker error code.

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
| `bars`, `on_articulation`, `grid` | facts shown when you listen, never a reason to refuse: the bars between the two points of a loop or a jump; whether every point falls within 20 ms of a section or phrase start, or of an articulation of novelty 0.3 or more; where the bars came from (`full`, `manual`, `degraded` when the analysis of either track is degraded, or `none`: no analysis of the decoding in place; `bars` is `null` without reliable bars) |
| `origin` | `sections`, `repeats`, `silence`, `structure`, `source`, `manual` (`fullcast music propose`) or `imported` (`fullcast music import`) |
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

### The sound heard, and its proof

A transition's listening sound is made by the worker (no GPU) with the very function that
makes the music of a chapter, without any gain or normalization, rounded to 16-bit integers
and written as FLAC, 48 kHz, stereo. Its form depends on the transition:

| Form | For | What it plays |
|---|---|---|
| `splice` | a loop, a jump, a crossing | `before_s` before the splice, `after_s` after it (10 s and 10 s) |
| `entry` | an entry | 1 s of silence, then `after_s` from the entry, faded in (10 s) |
| `stop` | a stop | `before_s` up to the stop, faded out (10 s), then 2 s of silence |
| `loop3` | a loop found by a repeat (origin `repeats`) | 3 s before the loop's start, the loop taken three times, then 6 s past its end |

`before_s` and `after_s` come from `[listen]` of `music/music.toml`; the window of `loop3` is
fixed. The register keeps, for each sound heard, the place of each splice in it (`splices`),
the digest of its samples, the decodings and the version of the geometry it was made from.

A kept transition is placed only when it is **verified** for the decodings in place and the
geometry in use. Otherwise it is to verify: the worker makes its sound again from the
decodings in place and compares it with the sound you heard, kept in its request's `media/`
folder. Four outcomes:

1. the same samples: verified, `how: same`;
2. at most one 16-bit unit apart anywhere: verified, `how: rounding`;
3. only when a decoding changed: the difference at least 60 dB under the sound over its whole
   length, every splice at the sample where you heard it: verified, `how: tolerance`, with the
   residual measured; how many transitions passed this way is said each time;
4. anything else: the check fails (`failed`, with its reason). The transition is to hear
   again; your decision stays as it is (still `kept`), and nothing of it is removed.

Without the file you heard (a request folder removed by hand), only the first outcome is
possible, by the digest of the sound made again. A check writes `verified` or `failed` only:
the sound you heard is never written over. When a chapter is mixed, each splice it lays is
compared again with the sound you heard, on the part of it the chapter really plays (another
splice nearby bounds it), before any fade-out of the cue and any gain; an empty part proves
nothing and refuses the transition.

`fullcast music check --sounds` does the check, after the other rules, for every kept
transition with its sound heard (the tracks are decoded first where needed), and ends with one
line of numbers: transitions verified, by tolerance, to hear again, not checked. A transition
to hear again, or one that could not be checked, gives exit code 1. It prints ids, numbers and
codes only.

### Importing transitions decided elsewhere

```
fullcast music import decided.tsv --dry-run
fullcast music import decided.tsv
```

Transitions you heard and decided with another tool, or in an earlier project, are taken into
the register from a table, so that none is proposed to you again and the ones you kept keep
their exact points. The import never decides a state: each row carries its own, and it is
written as it is.

**The table.** UTF-8 text, one transition per line, cells separated by tabs, a first line naming
the columns (in any order; an unknown column is refused; an empty line is skipped):

| Column | Value |
|---|---|
| `track` | required: a track id (`t0012`) or the path of the track's file exactly as `music/library.json` records it |
| `kind` | required: `loop`, `jump`, `entry`, `stop` or `cross` |
| `to_track` | a `cross` only: the track taken up, in the same two forms |
| `to_ending` | `yes` for a jump to the real end of the track, else empty |
| `from`, `to` | integer samples of the track's decoding, empty where the kind has none (as in the register) |
| `fade`, `shape` | required: the fade in samples and its shape (`linear`, `power`, `ramp`, `sqrt`) |
| `splice` | `centred` (the register's own geometry; the default) or `overlap`: a splice made "by overlap", converted as Fade shapes of a change says (`from = d − (k − k // 2)`, `to = v + k // 2`), its shape `ramp` or `sqrt` only |
| `state` | required: `proposed`, `kept` or `refused` |
| `heard` | a `kept` row: the sound you heard and decided on, a path absolute or relative to the table's folder; ignored (and counted) on another state |
| `heard_form`, `heard_before_s`, `heard_after_s` | with `heard`: its form (`splice`, `entry`, `stop`, `loop3`, as in the table above) and the seconds it plays before and after the transition |
| `decided_at` | the date of the decision (`2026-10-13`); the time of the import when empty |
| `remark` | your words, kept as the entry's remark |

**What it does.**

1. The whole table is read and checked first. One wrong row (a value that cannot be read, a
   point or a fade the register refuses at writing, a track not in the catalogue, `overlap`
   with another shape, a `kept` row whose `heard` file is not there) and nothing is written:
   every problem is listed with its line number. A row whose track is in the catalogue but not
   decoded yet is **held**: not written, counted, with the command that decodes it; run the
   import again afterwards.
2. Each row is judged against every entry of the register near it (same kind and tracks,
   every point within 20 ms). An entry already decided stands, whatever the row says: the row
   is counted as agreeing or disagreeing, each disagreement by entry id and both states. A
   `proposed` entry at the very same points and fade is decided by a `kept` or `refused` row,
   and left as it is by a `proposed` one. Otherwise the row is added, origin `imported`. So
   the same table imported twice writes once, and a refusal is never proposed again.
3. A `kept` row's sound is copied to `music/imported/`, named by the digest of its bytes (a
   file of that name is never written over), and becomes the entry's sound heard. The worker
   (no GPU; a session opens only for these rows) reads the digest of its samples and places
   its splices in its window as the rendering's geometry does. Since that sound was not made
   from this project's decodings, its `pcm` is empty: its check goes by outcome 3 above
   (tolerance), never by the rounding rule alone. Run `fullcast music check --sounds`: a
   transition that passes is placed; one that fails is to hear again, and comes back through
   `fullcast music ask`. A `kept` row without `heard` is kept without a sound heard, and stays
   to verify: nothing can check it, so the rendering plays it as it is, and `fullcast music
   check` keeps saying so (`transition_to_verify`).
4. One write of the register, under its lock. The counts are printed by kind and by state:
   added, decided, already there, agreeing, disagreeing, held, files copied; ids, line numbers
   and codes only, never a title or a file name. With `--dry-run`, the same counts, and
   nothing is written or copied.

### `fullcast music extract`

```
fullcast music extract t0012 --from 48.0 --to 63.5
```

A passage of a track, from `--from` to `--to` (seconds of the track; the end excluded), written
as it is (no gain, no fade) to `build/music/listen/t0012-2304000-3048000.flac`, whose path it
prints: the file to give as the `audio` of a `listen` request. The track is decoded first if it
is not. A passage that leaves the track is refused, and nothing is written. Like every listening
sound waiting for its request, the file can be made again: `fullcast music clean` may remove it
once its request has copied it.

### `fullcast music ask`

```
fullcast music ask
fullcast music ask t0012 t0033 --volume vol03
```

Makes the listening sounds of the transitions still to hear and puts them to you as requests
of kind `transition` (Transition requests, above). It takes every `proposed` entry of the
register that no request still open holds (only those of the tracks named, when you name
some), and first proposes again, once, every kept transition whose check failed (a new entry
citing it). The tracks are decoded where needed; each sound is made in the form of its
transition (The sound heard, and its proof) under `build/music/listen/`, then copied under
`review/requests/<id>/media/` by its request and removed from `build/`. A point you skipped
comes back with the sound you were first given.

One request per track, its transitions in the order of the track (by where each starts), so
that you hear them as they follow each other. Each item shows the track's id (`t0012`, or
`t0012 → t0033` for a crossing; never a title: the page gives the label the titles rule
allows), the sound with its splices marked, and facts in numbers and fixed words: the kind,
the points (`m:ss.sss`), the fade, the length of a loop or a jump in bars and in seconds, whether
its points fall on an articulation, where the bars come from (`full`, `manual`, `degraded`,
`none`), for a crossing the tempo of each track and how far apart they are, its origin, and
the entry it hears again. The bars of an analysis are not always regular (an equal length may
count 9 or 16 bars, a tempo may be half or twice the real one): the seconds are given beside
them, and an even or odd count is said only on a `full` or `manual` grid. None of these facts
refuses a transition; you decide. The defects you may tick once you refuse one, if you wish:
rhythm breaks, a note carries over, wrong place, too abrupt.

With `[plans] transitions = false`, `fullcast music ask` without a track asks nothing and says
so; tracks you name are asked as above.

The request is anonymous as soon as `read_up_to` is set, unless `--volume` names a volume you
have read. The register gets, for each transition asked, the sound you will hear (`listen`)
and its request and item. The command first files any answer already submitted (as `fullcast
music record`). It prints request ids, transition ids and numbers only.

### `fullcast music record`

```
fullcast music record
fullcast music record 20261221-100000-000000-ab12
```

Files your answers to transition requests in the register: every request answered and not
closed yet, or the one named. Only a submitted answer is read, never a draft. A kept transition
gets its state, the date, your remark and defects, and its first check, `how: same`, dated
from the decodings and the geometry of the sound you heard: if a decoding changed between the
sound and your answer, it is at once to verify. A refused one keeps your remark and defects,
and is never proposed again. A skipped point stays `proposed` and comes back at the next
`fullcast music ask`. The request is then closed. Run twice, it changes nothing; it removes
nothing under `review/requests/`, where the sound you heard stays as the proof of your
decision. It records a `music_answers_recorded` event (`kept`, `refused`, `skipped`) and prints
numbers and ids only. `fullcast music check`, `fullcast music render` and the `music` step of
`fullcast produce` file the answers first, so that none waits.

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
| `shown` | `[]` | track ids (`t0012`) whose title may show even with a reading boundary, or `"all"` for every track; any other track shows as its id while `read_up_to` is set |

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
| `same_share` | `0.20` | the share of fingerprints in common (0 to 1) from which `fullcast music add` links two tracks as the same sound without asking you; below it, from 0.05, the link is only proposed. Both numbers were measured on a real library of about 300 tracks: unrelated recordings never shared more than 0.3 % of their fingerprints, while the same recording from two editions shared most often between 20 and 100 % |

**`[source]`**: how far the plans follow a video source of the work (see Uses seen in a video
source). It changes what the planner reads, never a mix.

| Key | Default | Meaning |
|---|---|---|
| `follow` | `key_scenes` | `never`: the planner is shown no use; `key_scenes`: the uses of `high` confidence (the key scenes, where the work's music in its order is wanted) and the linked scenes of a `confidence` of 0.75 or more; `always`: every use and every linked scene |

**`[sheets]`** and **`[plans]`**: how much of the music is yours to decide (see the light path,
above). Neither changes a mix already made.

| Key | Default | Meaning |
|---|---|---|
| `[sheets] described_by` | `owner` | `owner`: you hear and describe each track; `ai`: the AI describes them, and you are asked nothing about them |
| `[plans] transitions` | `true` | `false`: new plans take no transition, and none is proposed nor asked unless you name a track |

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
