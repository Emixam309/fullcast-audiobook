# Media: dubbed episodes as a source of voices

fullcast can prepare episodes of a dubbed series or film (their audio tracks, their subtitles,
the voices separated from the music, the words with their times) to find in them reference
recordings for the voices of a book. This page describes the files of that work, the reading
boundary it keeps, and the values it uses that have not been measured yet. Every example is
invented.

A work keeps four places for its media:

| Folder | Kind | What it holds |
|---|---|---|
| `media/` | durable, yours: you open it | `media.toml`, and later the table of speakers, proposals and groups |
| `media-store/` | durable, **not to be opened** | what was decided on hidden episodes, until they become readable |
| `build/media/` | can be recomputed | audio tracks, clips, measures and states, under opaque names |
| `build/private/media/` | can be recomputed, text of the work | file names of the episodes, subtitles, timed words, listings |

## Rights

The voice of an actor taken from a commercial work is not yours. This tool cuts and measures
recordings; it gives you no right over them. Which sources you use, and what you do with the
voices made from them, is your responsibility.

## The settings file

`media/media.toml` lists the sources of episodes and, optionally, the settings of the media
work. Unknown keys are refused, every problem is named at once, and the file is always written
in one piece. It starts with `format = 1`.

```toml
format = 1

[[source]]
name = "serie-s1"
folder = "D:/videos/serie-s1"
pattern = "*.mkv"
dub = "serie"

[source.audio]
language = "en"
title_excludes = ["commentary"]

[[source.subtitles]]
role = "speakers"
language = "en"

[[source.episode]]
code = "e01"
fingerprint = "734003200:4f0c2a9e1b7d3c5a8e6f9b0d2c4a6e8f"
volume = "vol01"
```

Each `[[source]]` holds:

| Key | What it holds |
|---|---|
| `name` | the label of the source: lowercase letters, digits and dashes, 24 at most |
| `folder` | the folder of its episodes, absolute or relative to the work; it may be outside the work |
| `pattern` | optional: which files of the folder are episodes (`*.mkv`); never put a title in it |
| `access` | `auto` (default), `mount` or `copy`: how the engine container reads the folder (see "A folder the container cannot read") |
| `dub` | the dub group (one cast, one recording); by default the name of the source. Several sources may share a group |
| `language` | the language of the dubbed track; by default the language of the work |
| `story` | `book` (default): the source tells the book; `other`: it tells nothing of this book |
| `separate` | `true` (default): separate the voices from the music; `false` for a clean recording |
| `speaker` | optional: the whole source is one voice, under this label (a reading, an interview) |
| `[source.audio]` | chooses the audio track: `language`, `title_includes`, `title_excludes` |
| `[[source.subtitles]]` | one subtitle track and its `role`: `speakers` (who speaks, roughly when) or `dub_text` (the exact text of the dub); the same keys as `[source.audio]`, plus `speaker_separators` (default `/` and `&`) |
| `[[source.episode]]` | `code` (lowercase letters and digits, 12 at most), `fingerprint`, `volume` (`vol03`, or left out), and if needed `audio_stream` and `subtitle_streams` for an episode where the track choosers are not enough |

An episode is always named by its source and its code: `serie-s1:e05`. Two sources of one dub
group may each have an `e01`. A track is chosen by its language and its title, never by its
rank, which changes from one episode to the next.

**No file name.** The name of an episode's file often carries its title, so it is never
written here: an episode is known by its fingerprint (its size, and a hash of the start and the
end of the file; not its date, which a copy changes). The fingerprint does not see a file
rewritten in its middle at the same size, such as a repaired download.

**A path of this machine.** `folder` is a path on this computer. If the work is in a git
repository shared with other machines, keep `media/media.toml` out of it: add the line
`media/media.toml` to the work's `.gitignore`.

**Settings.** The tables `[prepare]`, `[clips]`, `[groups]`, `[reference]`, `[emotion]` and
`[lora]` are optional; each key left out keeps its default, listed under
[Provisional values](#provisional-values). `[prepare]` also has `keep_mix` (`false` by
default: whether to keep the mixed track once the voices are separated) and `separator`
(`"htdemucs"` by default, or `"roformer"`: which separator splits the voice from the rest; see
[Preparing episodes](#preparing-episodes)). `[emotion.keys]` maps
a reference key to a label of the emotion model; the keys written there are added to the four
defaults, a key of the same name replaces its label, and no default key is ever removed (the
example below gives five keys, `anger` with a new label):

```toml
[clips]
agreement = 0.85

[emotion.keys]
anger = "angry"
fear = "fea"
```

## Declaring a source

Three commands declare a folder of episodes and tie its episodes to volumes:

```
fullcast media add serie-s1 D:/videos/serie-s1 --pattern "*.mkv"
fullcast media tracks serie-s1
fullcast media assign serie-s1 e01-e04 vol01
```

**`fullcast media add <name> <folder>`** creates `media/` if needed, reads the files of the
folder (those of `--pattern` only, when given), gives each one a code and a fingerprint, reads
their tracks and writes the source in `media/media.toml`. Its options write the source's keys
as given: `--dub`, `--language`, `--story other`, `--no-separate`, `--speaker LABEL`,
`--access mount|copy` (see "A folder the container cannot read"). The code
of an episode is the `s01e05` read in its file name when every name holds one and only one;
else the one number that changes from name to name (`e05`); else the order of the names (`e01`,
`e02`...). No episode is tied to a volume yet. The pattern is written in `media/media.toml`:
never put an episode's title in it.

The command first decides how the engine container reads the folder (next section). Through
a mount, the tracks of every file are read once, without the GPU, the folder mounted once;
through a copy, only those of the first file. Their
numbers, codecs and language codes are kept in `build/media/sources/<source>/<code>/probe.json`.
A track title is free text the file writes, and may carry the episode's title: titles are kept
in the episode's private folder, `build/private/media/sources/<source>/<code>/track_titles.json`,
and so is a language label that is not a code (`track_languages.json`; `und` in `probe.json`).
When one single reading of the files satisfies all of them, the command proposes the track
choosers and writes them, by language code only, never by a title: the audio track, and a
subtitle track when every file has one text subtitle track read the same way. When several
readings fit (the original track and the dub in each file), the one whose audio is in the
source's language (`--language`, else the work's) is proposed; when none or several are, it
proposes nothing and you write `[source.audio]` yourself. A track in another known language
(the original) is never proposed for the dub, even when it is the only reading left. A
proposed subtitle track gets the role `speakers`; change it to `dub_text` when the track holds
the exact text of the dub.

**`fullcast media tracks <source> [episodes]`** lists the tracks of each episode (`e01-e03,e05`,
or all of them) and marks the ones the choosers take. A track is chosen by its language and by
its title, never by its rank. A language is written with two letters (`en`) or three (`eng`,
or both forms where they differ, such as `fre` and `fra`, `ger` and `deu`): the forms of one
language are the same, case ignored, and `pt` takes `pt-br`; a code the tool does not know is
compared as written. A language code is two or three letters, with at most one region or script part
(`pt-BR`, `es-419`, `zh-Hans`); any other label is free text. The title must hold every text of
`title_includes` and none of `title_excludes`, case ignored. An episode where a chooser finds no
track or several is refused, with the list of its tracks and the reason (`audio_none`,
`audio_ambiguous`, `subtitle_none`, `subtitle_ambiguous`). Correct the chooser, or fix the track of
that episode alone with `audio_stream` or `subtitle_streams` under its `[[source.episode]]`: they
come before the choosers. Subtitles that are pictures (`hdmv_pgs_subtitle`, `dvd_subtitle`) are not
read: `subtitle_is_image`. When the tracks kept for an episode are gone (`build/` or
`build/private/` deleted), the command reads them again. With `read_up_to` set, the track titles of
an episode that is not readable are shown as `(title hidden)`, and a language label that is not a
code as `und`.

**`fullcast media assign <source> <episodes> <volume>`** ties episodes to a volume, or to none
with `none`. **An episode that covers the end of one volume and the start of the next is tied
to the last volume it covers**: tied to the earlier one, it would reveal the start of the next
to whoever has read only that one.

**Fingerprints and file names.** The map from each code to its file is kept in
`build/private/media/sources/<source>/files.json`; when a file is renamed or moved inside the
folder, it is found again by its fingerprint. A file replaced under the same name by another
content is a new episode; the old code stays, its file gone. A file rewritten in its middle at
the same size keeps its fingerprint: the episode must then be prepared again. With `read_up_to`
set, an episode is shown by its source and its code (`serie-s1:e05`); its file name only once
it is readable. An error about an episode (a file that cannot be read, tracks the engine cannot
read) shows only its code and the episode's folder under `build/private/media/sources/`; its
message, which may cite the file, is in `errors.log` there.

`build/private/` can be deleted, like the rest of `build/`: the tracks of an episode whose
private files are gone (a work copied without that folder) are read again by the next command
that needs them, and the file map is made again by reading the folder.

## A folder the container cannot read

Docker does not mount a network drive: the engine then does not start, or starts on an empty
folder, and says neither. `fullcast media add` finds out how the container reads the folder,
and keeps the answer in `build/media/sources/<source>/access.json` (the mode, the reason, the
rate of the trial's copy and a print of the folder's path: never a path or a file name):

- on Windows, a UNC path (`\\nas\videos`) or a drive letter of a network drive is read
  through a **copy**, without a trial (a trial costs a container start and an unclear error);
- any other folder is tried: the tracks of its first file are read through the mount. When
  the engine reads the file, or reaches it and finds it unreadable (that file's failure is then
  listed with the others), the source is read through the **mount**. When the engine starts
  and does not find the file, the mount has failed. When the engine does not start, that is no
  proof: it must first start without the mount (if it does not, the command stops with the
  engine's start error, nothing copied), then the mount is tried a second time. On a proven
  failure of the mount, the same file is copied into the work and read again: readable that
  way, the source is read through a **copy**; unreadable that way too, the problem is
  elsewhere, and the command stops with the episode's `unreadable` error (the engine's words
  are in its `errors.log`).

**The copy.** In copy mode nothing of the source's folder is given to the engine's mounts. Each
episode is copied by blocks to `build/media/sources/<source>/<code>/source.part`, its size and
its fingerprint checked, then renamed `source<ext>`: the file's extension when it is a known
container (`mkv`, `mp4`, `m4v`, `avi`, `mov`, `webm`, `ts`, `m2ts`, `mka`, `flac`, `wav`,
`ogg`, `opus`, case ignored), else plain `source`; never its name. The engine reads its tracks
there, and the copy is deleted at once, whether the reading worked or not. One copy exists at
a time; a copy that fails or is interrupted removes its `source.part`, and what a killed run
left is deleted at the next launch. A copy that fails (a full disk, a file that changed during
the copy) is the episode's `copy_failed` error. In copy mode, `media add` reads the tracks of
the first episode only, and proposes the track choosers from it.

**What it costs.** Room: the size of the largest file of the source, on top of the rest, while
the episodes are prepared. Time: each file is read once in full over the network, about ten
seconds per gigabyte on a fast wired network, several minutes per episode on a slow one (not
measured); the rate of the first copy is measured, and `media add` tells the room and the time
per episode it expects. Extracting a deleted track again takes a new copy of the episode.

**How to avoid it, or undo a decision.** The key `access` of the source in `media/media.toml`
(`mount` or `copy`, or `--access` at `media add`) forces the mode and skips the detection;
`auto`, the default, lets the tool decide. When the episodes are on a network drive, move them
to a local drive and set the key `folder` of the source to their new place. When the folder is
local and the tool chose a copy (`mount_failed`, say after an engine that failed twice to
start), write `access = "mount"` in the source to read it through the mount.

## Subtitles

A subtitle track has one of two roles, set by its `role` in `[[source.subtitles]]`:

- `speakers`: who speaks, and roughly when. Its text may be another language, or another
  wording than the dub: only the speaker and the time of each line are trusted; the words of a
  clip come from what is heard in it.
- `dub_text`: the exact text of the dub (often the subtitles for the deaf and hard of
  hearing). The sounds it writes in brackets (`[door slams]`) are not words of the dub and are
  removed before its text is compared with what is heard.

A track is extracted in its own format, never converted (a conversion would lose the speaker
field), to `build/private/media/sources/<source>/<code>/subtitles/<role>-<rank>.<ext>`: `.ass`
for ASS and SSA, `.srt` for SubRip, `.vtt` for WebVTT. The file may be UTF-8, with or without
its byte order mark, or UTF-16 with its mark; Windows line ends are read too. What is read of
each format:

| Format | Times | Speaker | Text |
|---|---|---|---|
| ASS, SSA | to the hundredth of a second | the `Name` field of each `Dialogue` line of `[Events]` (`Comment` lines are skipped) | `{...}` tags (style, position) removed, drawings removed (what follows `\p1` up to the next `\p0`, or to the end of the line), `\N` turned into a space |
| SRT | to the millisecond | none | tags (`<i>`, `{\an8}`) removed, lines of one cue joined, a blank line inside a cue included |
| VTT | to the millisecond | the `<v Name>` tag, when there is one | every tag removed, a blank line inside a cue included; `NOTE`, `STYLE` and `REGION` blocks skipped |

The lines of a track become its cues, ordered by their start, in
`build/private/media/sources/<source>/<code>/cues.json`: each cue has an `id`
(`<role>-<track rank>-<cue rank on 5 digits>`, as `speakers-2-00017`), its `role`, `start` and
`end` in seconds, its `speakers`, its `text`, a `note` and `overlay`. A line left empty once its
tags and drawings are removed is not kept, nor is a line that ends before it starts, or as it
starts: one badly timed line does not cost the track. `overlay` is `true` for an ASS line laid
out on the picture, placed (`\pos(`, `\move(`) or sung in karaoke (`\k`, `\K`, `\kf`,
`\ko`): a sign or a song, most likely not speech. It stays a cue; `\an8` alone does not make
one. SRT and VTT lines are never overlays. A block of text without its timing line, after a
cue, is the rest of that cue cut by a blank line.

**Speaker names.** A name is read with the spaces at its ends removed, and two names are one
speaker when they differ only by case. A final parenthesis (`Brann (dialect)`) goes to the note
of the cue and makes no other speaker; in a shared name, the parenthesis of each name goes to
the note (`Ilse (off) / Brann` is `Ilse` and `Brann`). A name holding a separator of the track
(`speaker_separators`, by default `/` and `&`: `Ilse / Brann`) marks a shared line, with
several speakers: it gives no clip, but bounds the clips of the others. Nothing else is merged:
`Guard A` and `Guard B` are two speakers. A track that names nobody (SRT, a VTT without `<v>`
tags, an ASS file with empty `Name` fields) gives cues without speakers.

**Not read.** Subtitles that are pictures (`hdmv_pgs_subtitle`, `dvd_subtitle`) hold no text:
they are never extracted (`subtitle_is_image`). A file of another format, or not in one of the
encodings above, cannot be read. A malformed file (a time that cannot be read, a `Dialogue`
line before its `Format` line, a VTT file without its `WEBVTT` header, text before any timing
line) is the episode's `subtitle_unreadable` error: what is shown holds only the code and the
episode's folder; the line number and the field at fault are in `errors.log` there, never the
text of the line.

## Preparing episodes

```
fullcast media prepare serie-s1
fullcast media prepare serie-s1 e01-e03 --steps probe,extract
fullcast media prepare serie-s1 e05 --force
```

**`fullcast media prepare <source> [episodes]`** prepares the episodes of a source (all of
them, or those named as `e01-e03,e05`), in four steps you may restrict with `--steps`:

| Step | Card | What it makes |
|---|---|---|
| `probe` | no | the tracks of the file (`probe.json`), when they are not kept yet |
| `extract` | no | the dubbed track as `mix.flac`; each subtitle track under `build/private/` and its cues (`cues.json`) |
| `separate` | yes | the voice and the rest of the dubbed track, slice by slice, joined into `voice.flac` (one channel) and `rest.flac` (two channels), with the level of the voice (`levels.json`) |
| `transcribe` | yes | the words heard on `voice.flac` with their times, slice by slice, joined into `words.json` under `build/private/` |

The command first reads the folder again: a new file becomes an episode, its code taken from
its name, tied to no volume, and written in `media/media.toml` at once; a file whose name gives
the code of an episode already there gets the first free code (`e03`); two files of the same
content are one episode, and the command tells how many files it left aside, by a count, never
by a name; a file gone keeps its episode, marked missing and skipped. A fingerprint that cannot
be computed stops the command before any work: the error gives the folder of the episode whose
code the file's name gives (its `errors.log` names the file), which may be another episode
than the file at fault. When `access.json` is gone (a deleted `build/`, a source written by
hand), when the key `folder` of the source changed, or when its key `access` was removed after
forcing a mode, the way the engine reads the folder is found again on the first episode whose
file is there: removing the key `access` makes the detection again.

**Through a copy.** A source read through a copy (see "A folder the container cannot read")
is prepared the same way, but nothing of its folder is given to the engine: each episode whose
file is needed (its tracks not read yet, its extraction to make, or a deleted `mix.flac` to
extract again) is copied into the work, its tracks read and its tracks extracted, and the copy
deleted at once, whether that worked or not. One copy exists at a time, and all of them are
made before any work on the card; the tracks of the other episodes are read during their
preparation. Each copy is the step `copy` of the episode, in its progress, its `state.json` and
the events; a copy that fails is the episode's `copy_failed` and the others go on; what a
killed run left (`source.part`) is deleted at the next launch. It costs the room of the largest
file of the source on top of the rest, counted in the room checked before starting, and the
time of reading each file once over the network.

A source with `separate = false` (a clean recording) is not separated: its `voice.flac` is
the dubbed track brought to one channel, at its own rate, without the GPU, and there is no
`rest.flac`.

Then, without the GPU, the tracks of every episode are read and every episode is extracted;
then, with the GPU, every episode is separated, then every episode is transcribed. The engine
keeps one model on the card at a time: all the separations before all the transcriptions load
each model once per launch. An episode is shown by its source and its code only.

**Slices.** The separation cuts the dubbed track into fixed slices that overlap
(`separate_slice_seconds`, `separate_overlap_seconds`), on the length the extracted track
really has; the transcription cuts the voice in the middle of its silences, at most
`transcribe_slice_seconds` long, and a slice without voice is skipped. Each slice is one item
of the engine: a stop asked, a pause or the GPU guard act between two slices. Settings the
cutting cannot use (an overlap of 0, a slice not longer than twice its overlap) are refused
before any work. Changing a slice setting makes the separation (or the transcription) again
with the new slices.

**Resuming.** `build/media/sources/<source>/<code>/state.json` keeps, for each step, a digest
of what it read, the slices it finished, its state (`done`, `failed`, `suspect`, `skipped`) and,
when it failed, a code only: the message, which may cite the file, is in `errors.log` under
`build/private/`. A launch makes again only what is not current: a step whose inputs changed,
whose files are gone, or which stopped in its middle, from its first slice not finished. The
digest of a step counts the digest of the step before it, so a change makes again everything
that depends on it. A slice is trusted only when it is in `state.json` and its files are
there. An episode whose separation or transcription fails is marked failed for this launch;
the other episodes go on, and the next launch resumes it at its first slice not made.
`mix.flac` is deleted once the voice and the rest are made (`keep_mix = true` keeps it); a
separation to make again extracts it again.

**When a step fails.** An episode whose track choosers find no track or several is refused
(`audio_ambiguous`...: see `fullcast media tracks`); an episode whose extracted track is
shorter than the file announces by more than `incomplete_seconds`, or whose extraction fails,
is marked and skipped. When the separation's slices cannot be joined (a slice the separator
gave back shorter than its window, so that it no longer overlaps the next), its slices are not
kept: the episode is failed at the step `assemble`, and the next launch separates it again
from its first slice.

**Room.** Before extracting, the command adds up the length of the episodes it has to work on,
at `bytes_per_second` (plus the largest file of the source through a copy, said apart), and
stops with both figures, in MB, when the disk holds less. Through a copy, an episode whose
tracks were not read yet is checked again once they are.

**The two alerts.** `separation_suspect`: the rest is, on average, more than
`separation_gap_db` under the mix, so the voice is nearly the mix (a separation that failed
without an error). `no_speech_in_language`: on the first three slices with voice, the language
the transcription expects gets a mean probability under `language_floor` (an episode extracted
without its dubbed track, most likely). An alert marks the step `suspect`; it never stops the
other episodes, and the episode is still prepared.

**`--force`** makes the steps asked again even when they are current: use it for a file
repaired at the same size, which keeps its fingerprint. A separation made again counts one
more in `state.json`, which changes the digest of everything made from it.

**The two separators.** The key `separator` of `[prepare]` chooses it. `htdemucs`, the
default, is in the engine image. `roformer`, the separator of the former chain, is an option:
it is in the image only when the image was built with it, and chosen without it, the command
stops with the line that says how to build it. Both work at 44,100 Hz in two channels, so
`voice.flac` and `rest.flac` are at 44,100 Hz whatever the source's rate, and both give their
tracks at the level of the mix: the levels compare from one slice and one separator to the
other. A slice where a track would go over full scale is clipped by `htdemucs` and brought
down whole by `roformer`; the option also gets the mix through a 16-bit file, which clips a
window over full scale. Such slices are counted (`limited` in `state.json`), and nothing is
corrected. **Changing the separator makes the separation, the joining and the transcription of
every episode again**, not the tracks nor the extraction: the slices of one separator carry its
name and are never read for the other.

**What the engine image cannot do.** When the engine image cannot run a step (built before the
models it needs, or without the optional separator), the command stops with a line that says
to rebuild the engine image ([install](install.md), section 4) and the engine's own line,
which gives the build argument; when the image cannot provide a model (not in its cache, and
not downloadable), with the engine's line. These two lines hold nothing of the work: they are
shown even when a hidden episode is in the batch. No episode is marked failed, and the steps
done without the GPU stay done.

**What is shown.** The command prints the step and the state of each episode by its code, and
a count of the episodes prepared, skipped, failed and in alert. It never prints a file name, a
track title, a word or a subtitle line. Each step that ends (done, failed, suspect or skipped) is one
`media_episode` event in `build/events.jsonl`, with the source, the episode's code, the step,
its state and the seconds of audio it covered.

**`fullcast media status [source]`** shows, for each source (or the one named), its room
under `build/`, how the engine reads its folder (`mount` or `copy`, and why), and for each
episode the state of each step (with its code when it failed, and the slices over full scale
when there are some), its alerts, the separator that made its tracks (said to prepare again
when `separator` in `[prepare]` names another), and its room. It shows codes, numbers and
paths only, never a file name, so it shows hidden episodes too.

**`fullcast media clean <source> [episodes]`** removes the heavy tracks of the episodes: always
`mix.flac`; with `--rest` also `rest.flac`; with `--all` also `rest.flac` and `voice.flac` (the
next `media prepare` makes them again when they are needed). It removes those files only, in
the episodes' folders under `build/media/`: never the clips already cut, never anything in
`media/` or `media-store/`, and never anything in the source's folder.

## The reading boundary

With `read_up_to` set in `project.toml`, the media work keeps the same boundary as the rest of
fullcast; without it nothing is hidden. An episode tied to a volume follows that volume; an
episode tied to none is hidden.

- **Readable**: tied to a volume you have read (up to `read_up_to` included), or from a source
  with `story = "other"`. **Hidden**: every other episode.
- **Admitted for a volume**: readable, or tied to that volume or an earlier one. An unattached
  episode of a source that tells the book is admitted for no volume. **Admitted for the common
  part** (what plays in every volume): readable.
- **Shown voice**: a voice of `cast.json` that the cast listing shows without a volume: the
  narrator, the voices the volumes read play, and the voices they borrow.
- **The rule**: a text, a name, a file name or a sound of an episode only goes to work on a
  volume the episode is admitted for. Nothing in `media/` shows a hidden episode in clear.

A source with `story = "other"` tells nothing of the book (episodes of another work, used for
their voices): it is never hidden, and its clips are admitted everywhere. The tool cannot check
this: declaring `other` a source that tells the book lifts all these protections for it.

## For other parts of fullcast

Other parts of fullcast (the music, the casting) read the media work through
`fullcast.media` only: **never the folders of `build/media/` directly, never the video.**

- `sources(project)`, `episodes(project, source=None)`: the sources, and each episode with its
  code, volume, dub group, language, the state of each step and its alerts.
- `audio(project, ref, kind)`, `kind` among `voice`, `rest`, `mix`: the path of the track, or
  `None` when its file is not there (not prepared yet, or removed by `media clean`). `rest` is
  the track without voice: two channels at 44 100 Hz. `current` is false once the step that
  made it is out of date (a `--force` not finished, another `separator` in `media.toml`) until
  the episode is prepared again; `separator` names the one that made the track (empty for `mix`
  and for a voice not separated): count it in the digest of anything drawn from it.
- `is_readable(project, ref)`, `is_admitted(project, ref, volume)`, `episode_volume(project,
  ref)`: the reading boundary of an episode.
- `cues(project, ref, for_volume=...)`, `words(project, ref, for_volume=...)`: the subtitle
  lines and the timed words, only for a volume the episode is admitted for (`None`: the common
  part); otherwise a `MediaError` of code `episode_not_admitted`. Every other function gives
  numbers, codes, identifiers and paths only, and may be called on a hidden episode.
- `container_can_read(path)`: false on a network path; then `passing_copy(project, path,
  name)` copies the file to `build/media/tmp/<name><ext>` for the length of a `with` block and
  removes it on leaving, whatever happened.
- The worker session offers `media_probe`, `media_extract`, `separate` (pass
  `separator=load_config(project).prepare.separator`), `media_assemble` and
  `media_transcribe`; `fullcast media prepare <source> --steps probe,extract,separate` makes
  only part of the chain.

## Provisional values

These values were not measured on real material; each one can be set in `media/media.toml`,
in the table and under the key its name gives.

| Key | Default |
|---|---|
| `prepare.separate_slice_seconds` | `60.0` |
| `prepare.separate_overlap_seconds` | `2.0` |
| `prepare.transcribe_slice_seconds` | `120.0` |
| `prepare.silence_db` | `-45.0` |
| `prepare.min_silence` | `0.3` |
| `prepare.voice_db` | `-50.0` |
| `prepare.separation_gap_db` | `30.0` |
| `prepare.language_floor` | `0.5` |
| `prepare.bytes_per_second` | `250000` |
| `prepare.incomplete_seconds` | `2.0` |
| `clips.margin` | `0.4` |
| `clips.min_seconds` | `0.8` |
| `clips.lead` | `0.15` |
| `clips.tail` | `0.35` |
| `clips.window_seconds` | `1.2` |
| `clips.window_hop` | `0.6` |
| `clips.agreement` | `0.9` |
| `clips.other_voice` | `0.6` |
| `clips.far_from_centre` | `0.5` |
| `clips.centre_drop` | `0.25` |
| `clips.actor_change` | `0.35` |
| `clips.timbre_only_share` | `0.8` |
| `clips.batch` | `12` |
| `clips.edge_word` | `0.05` |
| `clips.edge_prob` | `0.3` |
| `clips.no_speech_voiced` | `0.15` |
| `clips.no_speech_prob` | `0.2` |
| `clips.language_prob` | `0.5` |
| `clips.clipping` | `0.001` |
| `clips.edge_margin` | `0.05` |
| `clips.edge_db` | `-35.0` |
| `clips.rematch` | `0.8` |
| `groups.min_sentence_seconds` | `0.8` |
| `groups.min_unit_seconds` | `1.0` |
| `groups.pause_seconds` | `0.6` |
| `groups.max_unit_seconds` | `15.0` |
| `groups.link` | `0.45` |
| `groups.attach` | `0.35` |
| `groups.doubt` | `0.1` |
| `groups.split_tighten` | `0.7` |
| `groups.representatives` | `5` |
| `reference.target_seconds` | `[8.0, 20.0]` |
| `reference.gap` | `0.35` |
| `reference.gap_same_sentence` | `0.2` |
| `reference.gap_min` | `0.05` |
| `reference.gap_max` | `1.0` |
| `reference.part_min_seconds` | `0.8` |
| `reference.part_edge` | `0.05` |
| `reference.part_end_pad` | `0.1` |
| `reference.part_text_score` | `0.9` |
| `reference.part_other_voice` | `0.6` |
| `emotion.keys` | `{"anger": "ang", "joy": "hap", "sadness": "sad", "calm": "neu"}` |
| `lora.min_clips` | `200` |
| `lora.min_seconds` | `600.0` |
| `lora.validation_share` | `0.05` |
| `lora.rank` | `32` |
| `lora.alpha` | `32` |
| `lora.learning_rate` | `0.0001` |
| `lora.steps` | `1000` |
| `lora.batch` | `1` |
| `lora.accumulation` | `16` |
| `lora.save_every` | `250` |
| `lora.keep` | `4` |
| `lora.slice_steps` | `4` |
| `lora.seconds_per_step` | `13.0` |
| `lora.compare_lines` | `12` |
