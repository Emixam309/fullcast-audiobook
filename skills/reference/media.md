# Media: dubbed media and audiobooks as sources of voices

fullcast can prepare the media items of a dubbed series, film or video (their audio tracks, their
subtitles, the voices separated from the music, the words with their times) to find in them
reference recordings for the voices of a book. A **media item** is one thing to watch or hear,
whatever it is: an episode of a series, a film, a video, a chapter of an audiobook. An audiobook
you own, a narrator playing roles, is a source too (see [An
audiobook as a source](#an-audiobook-as-a-source)). This page describes the files of that work, the
reading boundary it keeps, and the values it uses that have not been measured yet. Every example is
invented.

A work keeps four places for its media:

| Folder | Kind | What it holds |
|---|---|---|
| `media/` | durable, yours: you open it | `media.toml`, `speakers.tsv`, and later proposals and groups |
| `media-store/` | durable, **not to be opened** | what was decided on hidden media items, until they become readable |
| `build/media/` | can be recomputed | audio tracks, clips, measures and states, under opaque names |
| `build/private/media/` | can be recomputed, text of the work | file names of the media items, subtitles, timed words, listings |

## Rights

The voice of an actor taken from a commercial work is not yours. This tool cuts and measures
recordings; it gives you no right over them. Which sources you use, and what you do with the
voices made from them, is your responsibility.

## The settings file

`media/media.toml` lists the sources (dubbed media, audiobooks) and, optionally, the settings of the
media work. Unknown keys are refused, every problem is named at once, and the file is always written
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

[[source.media_item]]
code = "e01"
fingerprint = "734003200:4f0c2a9e1b7d3c5a8e6f9b0d2c4a6e8f"
volume = "vol01"
```

Each `[[source]]` holds:

| Key | What it holds |
|---|---|
| `name` | the label of the source: lowercase letters, digits and dashes, 24 at most |
| `folder` | the folder of its media items, absolute or relative to the work; it may be outside the work |
| `pattern` | optional: which files of the folder are media items (`*.mkv`); never put a title in it |
| `kind` | left out for videos; `audiobook`: only the audio files declared, one media item for each chapter (see "An audiobook as a source") |
| `access` | `auto` (default), `mount` or `copy`: how the engine reads the folder (see "A folder the container cannot read") |
| `dub` | the dub group (one cast, one recording); by default the name of the source. Several sources may share a group |
| `language` | the language of the dubbed track; by default the language of the work |
| `story` | `book` (default): the source tells the book; `other`: it tells nothing of this book |
| `separate` | `true` (default): separate the voices from the music; `false` for a clean recording (what an audiobook is declared with) |
| `speaker` | optional: the whole source is one voice, under this label (a reading, an interview) |
| `[source.audio]` | chooses the audio track: `language`, `title_includes`, `title_excludes` |
| `[[source.subtitles]]` | one subtitle track and its `role`: `speakers` (who speaks, roughly when) or `dub_text` (the exact text of the dub); the same keys as `[source.audio]`, plus `speaker_separators` (default `/` and `&`) |
| `[[source.media_item]]` | `code` (lowercase letters and digits, 12 at most), `fingerprint`, `volume` (`vol03`, or left out), and if needed `audio_stream` and `subtitle_streams` for a media item where the track choosers are not enough; `start` and `end` (both or neither, seconds, `0 <= start < end`) for a chapter of a file |

A media item is always named by its source and its code: `serie-s1:e05`. Two sources of one dub
group may each have an `e01`. A track is chosen by its language and its title, never by its
rank, which changes from one media item to the next.

**No file name.** The name of a media item's file often carries its title, so it is never
written here: a media item is known by its fingerprint (its size, and a hash of the start and the
end of the file; not its date, which a copy changes). The fingerprint does not see a file
rewritten in its middle at the same size, such as a repaired download.

**A path of this machine.** `folder` is a path on this computer. If the work is in a git
repository shared with other machines, keep `media/media.toml` out of it: add the line
`media/media.toml` to the work's `.gitignore`.

**Settings.** The tables `[prepare]`, `[clips]`, `[groups]`, `[reference]`, `[recordings]`,
`[emotion]` and `[lora]` are optional; each key left out keeps its default, listed under
[Provisional values](#provisional-values). `[prepare]` also has `keep_mix` (`false` by
default: whether to keep the mixed track once the voices are separated) and `separator`
(`"htdemucs"` by default, or `"roformer"`: which separator splits the voice from the rest; see
[Preparing media items](#preparing-media-items)). `[emotion.keys]` maps
a reference key to a label of the emotion model; the keys written there are added to the four
defaults, a key of the same name replaces its label, and no default key is ever removed (the
example below gives five keys, `anger` with a new label):

```toml
[clips]
agreement = 0.85

[emotion.keys]
anger = "ang"
rage = "ang"
```

## Declaring a source

Three commands declare a folder of media items and tie its media items to volumes:

```
fullcast media add serie-s1 D:/videos/serie-s1 --pattern "*.mkv"
fullcast media tracks serie-s1
fullcast media assign serie-s1 e01-e04 vol01
```

**`fullcast media add <name> <folder>`** (audio files take `--audiobook`, see below) creates
`media/` if needed, reads the files of the folder (those of `--pattern` only, when given), gives
each one a code and a fingerprint, reads their tracks and writes the source in `media/media.toml`.
Its options write the source's keys as given: `--dub`, `--language`, `--story other`,
`--no-separate`, `--speaker LABEL`, `--access mount|copy` (see "A folder the container cannot
read"). The code of a media item is the `s01e05` read in its file name when every name holds one and
only one; else the one number that changes from name to name (`e05`); else the order of the names
(`e01`, `e02`...). No media item is tied to a volume yet. The pattern is written in `media/media.toml`:
never put a media item's title in it.

The command first decides how the engine reads the folder (next section). Through
a mount, the tracks of every file are read once, without the GPU, the folder mounted once;
through a copy, only those of the first file. Their
numbers, codecs and language codes are kept in `build/media/sources/<source>/<code>/probe.json`.
A track title is free text the file writes, and may carry the media item's title: titles are kept
in the media item's private folder, `build/private/media/sources/<source>/<code>/track_titles.json`,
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

**`fullcast media tracks <source> [media_items]`** lists the tracks of each media item (`e01-e03,e05`,
or all of them) and marks the ones the choosers take. A track is chosen by its language and by
its title, never by its rank. A language is written with two letters (`en`) or three (`eng`,
or both forms where they differ, such as `fre` and `fra`, `ger` and `deu`): the forms of one
language are the same, case ignored, and `pt` takes `pt-br`; a code the tool does not know is
compared as written. A language code is two or three letters, with at most one region or script part
(`pt-BR`, `es-419`, `zh-Hans`); any other label is free text. The title must hold every text of
`title_includes` and none of `title_excludes`, case ignored. A media item where a chooser finds no
track or several is refused, with the list of its tracks and the reason (`audio_none`,
`audio_ambiguous`, `subtitle_none`, `subtitle_ambiguous`). Correct the chooser, or fix the track of
that media item alone with `audio_stream` or `subtitle_streams` under its `[[source.media_item]]`: they
come before the choosers. Subtitles that are pictures (`hdmv_pgs_subtitle`, `dvd_subtitle`) are not
read: `subtitle_is_image`. When the tracks kept for a media item are gone (`build/` or
`build/private/` deleted), the command reads them again; in copy mode, through a copy of the
media item, removed afterwards. With `read_up_to` set, the track titles of
a media item that is not readable are shown as `(title hidden)`, and a language label that is not a
code as `und`.

**`fullcast media assign <source> <media_items> <volume>`** ties media items to a volume, or to none
with `none`. **A media item that covers the end of one volume and the start of the next is tied
to the last volume it covers**: tied to the earlier one, it would reveal the start of the next
to whoever has read only that one.

**Fingerprints and file names.** The map from each code to its file is kept in
`build/private/media/sources/<source>/files.json`; when a file is renamed or moved inside the
folder, it is found again by its fingerprint. A file replaced under the same name by another
content is a new media item; the old code stays, its file gone. A file rewritten in its middle at
the same size keeps its fingerprint: the media item must then be prepared again. With `read_up_to`
set, a media item is shown by its source and its code (`serie-s1:e05`); its file name only once
it is readable. An error about a media item (a file that cannot be read, tracks the engine cannot
read) shows only its code and the media item's folder under `build/private/media/sources/`; its
message, which may cite the file, is in `errors.log` there.

`build/private/` can be deleted, like the rest of `build/`: the tracks of a media item whose
private files are gone (a work copied without that folder) are read again by the next command
that needs them, and the file map is made again by reading the folder.

## An audiobook as a source

For voices no dubbed video gives, take them from an audiobook you own, where one narrator plays
the roles:

```
fullcast media add narrator-tales D:/audiobooks/tales --audiobook --story other
fullcast media add narrator-saga D:/audiobooks/saga/part1.m4b D:/audiobooks/saga/part2.m4b --audiobook --dub saga
fullcast media prepare narrator-tales
fullcast scout groups narrator-tales
```

**Declaring.** `--audiobook` takes one folder, or one or several files of one folder; without
it, `media add` takes one folder only. Only audio files count, by their extension (case
ignored): `m4b`, `m4a`, `mp3`, `aac`, `flac`, `wav`, `ogg`, `opus`, `mka`; a cover, a cue sheet
or a text of the folder is skipped. `--pattern` still narrows a folder; it does not go with
files. The source is written with `kind = "audiobook"` and `separate = false`: nothing is
separated, `voice.flac` is the file brought to one channel. For an audiobook with music, set
`separate = true` by hand and it is separated like any source. No subtitle track is proposed
(the chapter track of an audio file can look like one). Every file is read at `media add`, in
copy mode too (one copy at a time, removed once read), since its chapters decide its media items;
a file that cannot be read refuses the whole command and no source is written.

**Chapters.** A file with two chapters or more gives one media item for each, `<file code>c<NN>`
(`e01c03`), with its window (`start`, `end`) in `media.toml`; empty chapters are left out. A
file with no chapter, or one, is one media item. Only the times of the chapters are read, never
their titles. Each chapter is prepared on its own clock, its own length checked. A file of
several hours without chapters is held whole in memory by the joining and the clips: cut it
into smaller files first.

**The files declared, no more.** An audiobook never grows by itself: `media prepare` adds no
media item for another audio file of the folder. It counts those no source declares, and you
declare them with another `media add` (with the same `--dub` when it is the same narrator).

**Story.** With `story = "book"`, the default, a media item tied to no volume stays hidden past
the reading boundary, as a video does. An audiobook of another work takes `--story other`.

**Who speaks.** With no subtitle, the unit is the sentence heard, and `scout groups` gathers
the narrator's voices into groups, one for each role you can then name (see
[Sources without speaker names](#sources-without-speaker-names)). A reading in one voice takes
`--speaker LABEL` instead.

## A folder the container cannot read

The Windows engine needs no mount, but the rule below is the same for it: a network drive is
read through a copy.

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
  elsewhere, and the command stops with the media item's `unreadable` error (the engine's words
  are in its `errors.log`).

**The copy.** In copy mode nothing of the source's folder is given to the engine's mounts. Each
media item is copied by blocks to `build/media/sources/<source>/<code>/source.part`, its size and its
fingerprint checked, then renamed `source<ext>`: the file's extension when it is a known container
(`mkv`, `mp4`, `m4v`, `avi`, `mov`, `webm`, `ts`, `m2ts`, `mka`, `flac`, `wav`, `ogg`, `opus`,
`mp3`, `m4a`, `m4b`, `aac`, case ignored), else plain `source`; never its name. The engine reads its
tracks there, and the copy is deleted at once, whether the reading worked or not. One copy exists at
a time; a copy that fails or is interrupted removes its `source.part`, and what a killed run left is
deleted at the next launch. A copy that fails (a full disk, a file that changed during the copy) is
the media item's `copy_failed` error. In copy mode, `media add` reads the tracks of the first media item
only, and proposes the track choosers from it (every file for an audiobook; a file is then copied
once for all its chapters).

**What it costs.** Room: the size of the largest file of the source, on top of the rest, while
the media items are prepared. Time: each file is read once in full over the network, about ten
seconds per gigabyte on a fast wired network, several minutes per media item on a slow one (not
measured); the rate of the first copy is measured, and `media add` tells the room and the time
per media item it expects. Extracting a deleted track again takes a new copy of the media item.

**How to avoid it, or undo a decision.** The key `access` of the source in `media/media.toml`
(`mount` or `copy`, or `--access` at `media add`) forces the mode and skips the detection;
`auto`, the default, lets the tool decide. When the media items are on a network drive, move them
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
line) is the media item's `subtitle_unreadable` error: what is shown holds only the code and the
media item's folder; the line number and the field at fault are in `errors.log` there, never the
text of the line.

## Preparing media items

```
fullcast media prepare serie-s1
fullcast media prepare serie-s1 e01-e03 --steps probe,extract
fullcast media prepare serie-s1 e05 --force
```

**`fullcast media prepare <source> [media_items]`** prepares the media items of a source (all of
them, or those named as `e01-e03,e05`), in four steps you may restrict with `--steps`:

| Step | Card | What it makes |
|---|---|---|
| `probe` | no | the tracks of the file (`probe.json`), when they are not kept yet |
| `extract` | no | the dubbed track as `mix.flac`; each subtitle track under `build/private/` and its cues (`cues.json`) |
| `separate` | yes | the voice and the rest of the dubbed track, slice by slice, joined into `voice.flac` (one channel) and `rest.flac` (two channels), with the level of the voice (`levels.json`) |
| `transcribe` | yes | the words heard on `voice.flac` with their times, slice by slice, joined into `words.json` under `build/private/` |

The command first reads the folder again: a new file becomes a media item, its code taken from
its name, tied to no volume, and written in `media/media.toml` at once; a file whose name gives
the code of a media item already there gets the first free code (`e03`); two files of the same
content are one media item, and the command tells how many files it left aside, by a count, never
by a name; a file gone keeps its media item, marked missing and skipped. A fingerprint that cannot
be computed stops the command before any work: the error gives the folder of the media item whose
code the file's name gives (its `errors.log` names the file), which may be another media item
than the file at fault. When `access.json` is gone (a deleted `build/`, a source written by
hand), when the key `folder` of the source changed, or when its key `access` was removed after
forcing a mode, the way the engine reads the folder is found again on the first media item whose
file is there: removing the key `access` makes the detection again. An audiobook is the
exception to the first sentence: no file becomes a media item by itself (see "An audiobook as a
source").

**Through a copy.** A source read through a copy (see "A folder the container cannot read")
is prepared the same way, but nothing of its folder is given to the engine: each media item whose
file is needed (its tracks not read yet, its extraction to make, or a deleted `mix.flac` to
extract again) is copied into the work, its tracks read and its tracks extracted, and the copy
deleted at once, whether that worked or not. One copy exists at a time, and all of them are
made before any work on the card; the tracks of the other media items are read during their
preparation. Each copy is the step `copy` of the media item, in its progress, its `state.json` and
the events; a copy that fails is the media item's `copy_failed` and the others go on; what a
killed run left (`source.part`) is deleted at the next launch. It costs the room of the largest
file of the source on top of the rest, counted in the room checked before starting, and the
time of reading each file once over the network.

A source with `separate = false` (a clean recording) is not separated: its `voice.flac` is
the dubbed track brought to one channel, at its own rate, without the GPU, and there is no
`rest.flac`.

Then, without the GPU, the tracks of every media item are read and every media item is extracted;
then, with the GPU, every media item is separated, then every media item is transcribed. The engine
keeps one model on the card at a time: all the separations before all the transcriptions load
each model once per launch. A media item is shown by its source and its code only.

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
there. A media item whose separation or transcription fails is marked failed for this launch;
the other media items go on, and the next launch resumes it at its first slice not made.
`mix.flac` is deleted once the voice and the rest are made (`keep_mix = true` keeps it); a
separation to make again extracts it again.

**When a step fails.** A media item whose track choosers find no track or several is refused
(`audio_ambiguous`...: see `fullcast media tracks`); a media item whose extracted track is
shorter than the file announces by more than `incomplete_seconds`, or whose extraction fails,
is marked and skipped. When the separation's slices cannot be joined (a slice the separator
gave back shorter than its window, so that it no longer overlaps the next), its slices are not
kept: the media item is failed at the step `assemble`, and the next launch separates it again
from its first slice.

**Room.** Before extracting, the command adds up the length of the media items it has to work on,
at `bytes_per_second` (plus the largest file of the source through a copy, said apart), and
stops with both figures, in MB, when the disk holds less. Through a copy, a media item whose
tracks were not read yet is checked again once they are.

**The two alerts.** `separation_suspect`: the rest is, on average, more than
`separation_gap_db` under the mix, so the voice is nearly the mix (a separation that failed
without an error). `no_speech_in_language`: on the first three slices with voice, the language
the transcription expects gets a mean probability under `language_floor` (a media item extracted
without its dubbed track, most likely). An alert marks the step `suspect`; it never stops the
other media items, and the media item is still prepared.

**`--force`** makes the steps asked again even when they are current: use it for a file
repaired at the same size, which keeps its fingerprint. A separation made again counts one
more in `state.json`, which changes the digest of everything made from it.

**The two separators.** The key `separator` of `[prepare]` chooses it. `htdemucs`, the
default, is in every engine. `roformer`, the separator of the former chain, is an option:
it is there only when it was asked for (`fullcast engine install --separator-roformer` on
Windows, a build argument of the Docker image), and chosen without it, the command stops with the
line that says how to add it. Both work at 44,100 Hz in two channels, so
`voice.flac` and `rest.flac` are at 44,100 Hz whatever the source's rate, and both give their
tracks at the level of the mix: the levels compare from one slice and one separator to the
other. A slice where a track would go over full scale is clipped by `htdemucs` and brought
down whole by `roformer`; the option also gets the mix through a 16-bit file, which clips a
window over full scale. Such slices are counted (`limited` in `state.json`), and nothing is
corrected. **Changing the separator makes the separation, the joining and the transcription of
every media item again**, not the tracks nor the extraction: the slices of one separator carry its
name and are never read for the other.

**What the engine cannot do.** When the engine cannot run a step (made before the models it
needs, or without the optional separator), the command stops with a line that says to rebuild the
engine image ([engine](../../docs/developing/engine.md), section 4) and the engine's own line,
which says what to add: with the Windows engine, that is the line to follow. When the engine
cannot provide a model (not in its cache, and
not downloadable), with the engine's line. These two lines hold nothing of the work: they are
shown even when a hidden media item is in the batch. No media item is marked failed, and the steps
done without the GPU stay done.

**What is shown.** The command prints the step and the state of each media item by its code, and
a count of the media items prepared, skipped, failed and in alert. It never prints a file name, a
track title, a word or a subtitle line. Each step that ends (done, failed, suspect or skipped) is one
`media_item` event in `build/events.jsonl`, with the source, the media item's code, the step,
its state and the seconds of audio it covered.

**`fullcast media status [source]`** shows, for each source (or the one named), its room
under `build/`, how the engine reads its folder (`mount` or `copy`, and why), and for each
media item the state of each step (with its code when it failed, and the slices over full scale
when there are some), its alerts, the separator that made its tracks (said to prepare again
when `separator` in `[prepare]` names another), and its room. It shows codes, numbers and
paths only, never a file name, so it shows hidden media items too.

**`fullcast media clean <source> [media_items]`** removes the heavy tracks of the media items: always
`mix.flac`; with `--rest` also `rest.flac`; with `--all` also `rest.flac` and `voice.flac` (the
next `media prepare` makes them again when they are needed). It removes those files only, in
the media items' folders under `build/media/`: never the clips already cut, never anything in
`media/` or `media-store/`, and never anything in the source's folder.

## The reading boundary

With `read_up_to` set in `project.toml`, the media work keeps the same boundary as the rest of
fullcast; without it nothing is hidden. A media item tied to a volume follows that volume; a
media item tied to none is hidden.

- **Readable**: tied to a volume you have read (up to `read_up_to` included), or from a source
  with `story = "other"`. **Hidden**: every other media item.
- **Admitted for a volume**: readable, or tied to that volume or an earlier one. An unattached
  media item of a source that tells the book is admitted for no volume. **Admitted for the common
  part** (what plays in every volume): readable.
- **Shown voice**: a voice of `cast.json` that the cast listing shows without a volume: the
  narrator, the voices the volumes read play, and the voices they borrow.
- **The rule**: a text, a name, a file name or a sound of a media item only goes to work on a
  volume the media item is admitted for. Nothing in `media/` shows a hidden media item in clear.

A source with `story = "other"` tells nothing of the book (media items of another work, used for
their voices): it is never hidden, and its clips are admitted everywhere. The tool cannot check
this: declaring `other` a source that tells the book lifts all these protections for it.

## The speakers table

`media/speakers.tsv` says which speaker of the subtitles is which voice of the book: tabs, one
header line, `#` for a comment. Each line is the unit everything later works on: the clips
kept, the centre of a voice, its register.

| Column | What it holds |
|---|---|
| `id` | `spk-NNNN`, written by the tool |
| `dub` | the dub group |
| `speaker` | the speaker's name in the subtitles; `group-NNNN` for a group without a name; **the line's `id` while the name is hidden** |
| `media_items` | optional: ranges qualified by their source (`serie-s1:e01-e12, serie-sp:e01`) where the line holds (a character whose voice changes). Among the general lines of one speaker, two ranges never overlap, and a line without a range holds for the media items no other covers |
| `volume` | optional: the line holds **for that volume only** (a voice of one volume, kept in that volume's block of `cast.json`). Empty: a general line. A line for a volume may cover a general line: it serves when working on that volume |
| `voice` | the voice of `cast.json`; empty until decided |
| `label` | what you wrote when naming a group in the page |
| `use` | `yes` or `no` (a speaker left out: a crowd, a sign, the voice of another actor) |
| `same_as` | for a group: the `id` of the line it is the same voice as; never a line that is itself the same as another |
| `split` | for a group: `yes` when two voices are mixed in it |
| `recheck` | for a named group: `yes` when its tie is doubtful; empty it once confirmed |
| `aliases` | other spellings of the same speaker, separated by `|` |
| `note` | free text |

A subtitle name is read with its edge spaces removed and its case ignored; a final parenthesis
(`Brann (dialect)`) goes to the note and makes no other speaker; a name of several speakers
(`Ilse / Brann`) marks a shared line; two names one letter or one final number apart
(`Guard A`, `Guard B`) are two speakers.

**A readable line and a hidden line.** A line is **hidden** when no readable media item it covers
names its speaker, when one of its names (speaker or alias) is heard in the media items it covers
but in no readable one, when it is for a volume past `read_up_to`, or when its `voice` is not a
shown voice. A spelling heard nowhere (one you typed) decides nothing. A hidden line keeps only `id`, `dub`, `speaker` (its `id`, or `group-NNNN`) and `use` in
the file; its name and its other columns wait in the hidden store. When it becomes readable,
they come back. A voice that is not shown, written by hand on a readable line, makes that line
hidden at the next command. Every write reads the file again first and refuses if someone else
changed it meanwhile.

## The hidden store

`media-store/`, at the root of the work, holds what was decided on hidden media items:
`speakers/<dub>.tsv` (the hidden lines of the table, every column, plus `held`: the unread
media items whose subtitles name the line, kept while their subtitles are missing), `counters.json` (the
numbers of the identifiers, never given twice) and a one-line `README.txt`. **Do not open it**:
it has the status of the annotations of a volume you have not read. It is durable, out of
`build/`, and goes into version control with the rest of the work; `fullcast media clean` never
touches it. No file name in it comes from the work, and no command ever quotes its content:
they give paths, identifiers and counts.

At the start of every media command (`fullcast media status`, `fullcast media prepare`
and the others), what became readable (the boundary moved, an
media item was tied to a volume, a voice became shown) leaves the store, and what became hidden
goes into it. The new place is written first, the old one cleared after: run again after a cut,
nothing changes but the old entry going. When the file already holds other values for a line
coming back, nothing is overwritten, both stay, and the command prints `reveal_conflict` with
the line's `id`.

## Speakers

`fullcast scout speakers <dub>` reads the subtitle lines of the `speakers` role in the prepared
media items of a dub group and prints, for each speaker: its line in the table, its lines and
their seconds, the media items it speaks in, its shared lines, and the near spellings (names one
letter apart, candidates for `aliases`; `Guard A` and `Guard B` are never near). A line that
names nobody counts for nobody; a shared line (`Ilse / Brann`) counts as shared for each, never
in their lines or seconds; a line laid out on the picture (a sign, a song) is left out. A
spelling listed in a line's `aliases` counts for that line. It adds a line to
`media/speakers.tsv` for every speaker that has none, and never changes the lines you filled.

**Everything said of a named speaker comes from the media items you have read**: its numbers, its
media items, its spellings. A speaker seen only in media items not read yet enters the table under
its id, its name in the hidden store, and the screen only gives an anonymous total: so many
speakers, so many lines in media items not read yet. The names of every line, hidden ones
included, are rewritten each time in `build/private/media/dubs/<dub>/speakers.json`.

- `--volume vol03`: the same table computed on the media items admitted for that volume, written to
  `build/private/media/speakers/<dub>-vol03.tsv`; the screen keeps the counts and the path. It
  is for an agent working on a volume you have not read.
- `--set ID COLUMN=VALUE...`: writes columns of a line (`fullcast scout speakers serie-s1 --set
  spk-0002 voice=Ilse`); any column but `id` and `dub`. A readable line is written in
  `media/speakers.tsv`; a hidden line, or one that becomes hidden (a voice that is not shown, a
  volume past `read_up_to`), in the hidden store. Neither the value nor the name is printed.
- `--add SPEAKER --volume V`: adds a line for that volume only (the voice a speaker has in that
  volume alone), placed by the same rule.

## Clips

`fullcast scout clips <dub> --all` (or `--speaker S...`, or `--voice V`: one of the three)
cuts and measures every line of the chosen lines of `media/speakers.tsv` (`use = yes`) in the
prepared media items of a dub group; `--media-items serie-s1:e01-e03, serie-sp:e01` keeps to those
media items (ranges qualified by their source, as in the table: a dub group may span sources). A
hidden line is chosen by its id; an unknown speaker is refused, and the error proposes only the
speakers of readable lines. The screen gives counts only: clips cut, clips kept, lines where no
word was heard, errors.

For each line of a speaker in the subtitles (a unit; for a source without speaker names, see
[Sources without speaker names](#sources-without-speaker-names)), on `voice.flac`:

1. the window is the line widened by `margin` on each side, never running into a line of
   another speaker: a shared line (`Ilse / Brann`), a line laid out on the picture or a line
   that names nobody bounds it, and gives no clip itself. A source of one voice (`speaker`) has
   no bound;
2. the engine transcribes the window, drops the edge words stuck to the cut or unsure, cuts
   again to keep `lead` seconds before the first word and `tail` after the last when the
   window allows, and transcribes the clip a second time: `agreement` compares the two. The
   text of a `dub_text` line over the unit (its bracketed sounds removed) is checked against
   the words heard and becomes the clip's text (`text_source = dub_text`);
3. a voice print of the whole clip and of its sliding windows, and its measures.

Steps 1 to 3 are made once per clip and kept per media item, in
`build/media/sources/<source>/<code>/`: `clips/<hundredths>.wav`, `clips.tsv` (numbers only)
and `embeddings.npz`; the texts heard and the subtitle of each clip go to `texts.tsv` under
`build/private/`. A second run cuts only the windows not cut yet (a new media item, a line added,
a window whose neighbours moved, a batch that failed); a media item separated again (another
`separator`, or `media prepare --force`) has all its clips cut again. Of two neighbouring
clips holding the same words, the first is kept.

Then, per line of the table (the clips of a line `same_as` another count for that one), without
the GPU, in `build/media/dubs/<dub>/rows/<id>/`: the centre of the voice in two passes (the
quarter furthest away left out of the second, against wrong attributions), each clip's
distance to it and its worst window (`row.tsv`), and the centre of each media item
(`centre.json`). The **register is relative to the line**: a clip's `intensity` is the mean of
its deviations of level, pitch and brightness from the line's, and `level` (`low`, `mid`,
`high`) ranks it by thirds, so the ordinary tone of a speaker who always shouts is `mid`. These
numbers are made again whenever the clips of a line change (a range added, a line merged).

**Flags, never filters**: nothing is removed, each clip carries its flags. In `clips.tsv`:
`overlap` (another speaker's line covers it), `text_unsure` (`agreement` under `agreement`),
`no_speech` (`voiced` under `no_speech_voiced` or a word under `no_speech_prob`: words written
where nearly nothing is voiced), `tight_edge` (less silence than wanted at an edge, by more than
`edge_margin`, or an edge louder than `edge_db`), `clipped`, `short` (under `min_seconds`),
`language` (the language heard is likely not the source's), and the alerts of the media item
(`separation_suspect`, `no_speech_in_language`). In `row.tsv`: `other_voice` (the worst window
is far from the line's centre) and `far_from_centre` (the whole clip is: a moved voice is still
the character, so this alone sets nothing aside).

Once clips are made, `fullcast scout speakers` adds two signals under each line, computed on
the media items you have read only (on the admitted ones with `--volume`, written privately):

- **the voice moves away** in a media item, with the distance of its centre from the line's
  (over `actor_change`): another actor? declare another dub group or a range of media items;
- **timbre only?**: the share of the line's clips flagged `text_unsure` or `language` reaches
  `timbre_only_share`.

## Sources without speaker names

What a unit of `scout clips` is depends on the source:

| the source | its unit | whose it is |
|---|---|---|
| declares `speaker` (a source of one voice: a reading, an interview) | the sentence heard | the line of that label, which `scout speakers` adds; no grouping, and no neighbour bounds its windows |
| has lines of the `speakers` role that name someone | the subtitle line | the speaker it names (see [Speakers](#speakers)) |
| has lines of the `speakers` role that name nobody | the subtitle line | nobody yet: the groups will name it |
| has no line of the `speakers` role | the sentence heard | nobody yet: the groups will name it |

A **sentence heard** comes from the words of `words.json`: it ends after a word the language
takes for the end of a sentence, or before a pause of at least `pause_seconds` (`[groups]`); a
sentence longer than `max_unit_seconds` is cut at its longest pause, again until it fits; one
shorter than `min_sentence_seconds` is not kept. The sentences of a media item are written once
in `build/private/media/sources/<source>/<code>/units.json` and read back after: the same
words always give the same units. Their voices are grouped by
[Voices without names](#voices-without-names).

## Voices without names

`fullcast scout groups <dub>` groups the voices of the media items whose units name nobody (the
last two rows of the table above). Each unit is cut once, as `scout clips` cuts a line, its
window bounded by the units next to it. A source declared `speaker` is never grouped: all its
sentences are its label's.

Short clips give unreliable voice prints, so they found no group:

1. the voice prints of the units of at least `min_unit_seconds` are grouped by likeness within
   each media item (under `link`); groups are then joined across media items (and pieces of one voice
   inside a media item) by their centres under `centre_link`, tighter than `link` because centres
   are closer than clips;
2. a group of fewer than `min_group_units` units, counted over all media items, is dissolved;
3. each shorter unit, and each unit of a dissolved group, is attached to the group whose centre
   is closest when its distance to it is under `loose_link`, else it is **left out**.

A unit left out belongs to no line: it gets none in `media/speakers.tsv`, and `scout clips` and
`scout candidates` take nothing of it. The screen only counts them ("N unit(s) too short or too
far from every group: left out"). The five values (`min_unit_seconds`, `link`, `loose_link`,
`min_group_units`, `centre_link`) are provisional, set from one real media item.

Each group gets a line `group-NNNN` in `media/speakers.tsv`, and
`build/media/dubs/<dub>/groups.json` keeps, per group, its centre, its clips, its count per
media item, its seconds and up to `representatives` clips close to its centre, from different
media items first, **taken from the media items you have read only**. The screen gives each group of
a media item you have read with its counts; a group heard only in media items not read yet shows in a
count, nothing more.

A group is a candidate you confirm, never a finding. **Run again** (after adding media items), each
group found takes the number of the group of the run before that holds most of its clips, else
of the kept centre closest to it when that one is under `attach` and the next is further by
`doubt` at least; any other group takes a new number. Your three gestures, by
`fullcast scout speakers <dub> --set group-NNNN COLUMN=VALUE` (or in the page):

| gesture | columns | what follows |
|---|---|---|
| name it | `label`, and `voice` when you chose a voice of the book | the group is a line like any other: `scout clips` and `scout candidates` take it |
| join it to another | `same_as` on the group absorbed | its units count for the line it names |
| flag two voices mixed | `split = yes` | at the next run its units alone are grouped again, tighter (`link` and `centre_link` × `split_tighten`, the other values as above); the pieces take new numbers; the old line stays, `use = no`, its note naming the groups that replace it |

**To listen to again.** A group that carries a decision and that the next run finds nowhere, or
finds twice (two groups near its centre), gets `recheck = yes`: its line and its label stay as
they are, and it gives no clip until you confirm it by emptying `recheck`. A name never moves to
another voice in silence.

**Kept centres.** The centre of every group whose line carries a decision (a label, a voice, a
join, a split, `recheck`, `use = no`) is written, numbers only, in `media/groups/<dub>.json` as
soon as you set it; a group heard only in media items not read yet keeps its centre in the hidden
store, `media-store/groups/<dub>.json`, and the centre comes out when one of its media items
becomes readable. With `build/` deleted, the grouping made again finds each decided group by
its centre and gives it its number back.

**Listening without the page.** The representative clips of each group are copied into
`build/media/dubs/<dub>/groups/<group>/`, one `.wav` per clip, named by the clip's id.

## Recordings

Inside one audiobook, or one series, the sound changes: another room, another microphone or
mastering, from a chapter to the next or in the middle of one. A reference and the clips of a
training set come from **one recording**, never mixed. `fullcast scout recordings <source>`
finds which parts of a source share one:

1. each prepared media item's `voice.flac` is cut into `parts` equal parts (fewer when a part would
   last less than `min_part_seconds`, one at least). Per part, on the frames that hold speech:
   the mean spectrum in third-octave bands from 80 Hz (to about 13 kHz, a band above what the
   file can hold left out), centred on its mean, so the level of a recording does not count; and
   the noise floor, in dB under the speech. A part with no sound has no measure;
2. the parts of the source are grouped by the mean difference of their spectra per band, the
   noise floor counting as one more band weighted `floor_weight`, while it stays under
   `link_db`. The **main recording** is the group with the most seconds; a part of another group
   joins it when its spectrum is within `join_db` of the main's and its floor within
   `join_floor_db`.

The six values are the `[recordings]` settings. Only new or changed media items are measured again,
and a run where nothing changed, settings included, does nothing. The command measures on the
files, without the GPU. The screen gives ids, codes and numbers only, hidden media items included,
as `fullcast media status`: the main recording (`<source>:r1`) and each other one (`r2`...), by
decreasing seconds, with its parts, its media items, its seconds, its distance to the main and its
floor; then one line per media item, one id per part (`-`: no sound); and how many media items are not
prepared. An id may name another recording when the command is run again on a source that grew.

**Reading the result.** One id over the whole source: nothing to choose. A second id over a few
media items or a few parts: another session or another mastering, left aside by default. In a dubbed
series, keep the rule of one season per reference: a source for each season, and a recording of
that season. The values are provisional, and a likeness that was measured is a lead: the ear
decides.

**The recording of a clip** is that of the part holding the middle of the clip. It is read when
needed, never written in `clips.tsv`; a clip has none when its source was not measured, or when
its media item's voice track changed since.

**One recording per voice.** `scout candidates`, `scout draft` and `scout dataset` keep to one
recording of the voice's admitted clips: the one of `--recording <source>:rN`, else the main
recording of the measured source that gives the voice the most clean seconds. The clips of other
recordings, and those with none, are set aside, and one line gives their seconds per recording.
The tool never takes another recording on its own: when the voice has nothing in the one kept
to, `scout draft` writes nothing and `scout dataset` refuses, saying what each recording holds
(`nothing_in_recording`). An id that does not exist is refused, with those that do
(`unknown_recording`). While no clip of the voice has a recording, nothing is set aside.

## Candidates

`fullcast scout candidates <voice> [--key K] [--level low|mid|high] [--all] [--volume V]
[--recording R]` lists the clips of the lines tied to a voice of `cast.json`, to choose its reference: one line
per clip with `clip`, `source`, `media_item`, `volume` (the volume of its media item), `seconds`,
`level`, `intensity`, `distance` (to the line's centre), `worst_window`, `agreement`, `flags`,
`recording` (empty when not measured),
`start` and `end` (the clip's window in its media item, in seconds: the `window` of a part of a
proposal), `path` (the clip's file, relative to the project folder, to listen to it), the scores of the
emotion model when there are some (`emo_<label>`), then `text_source`, `text`, `heard` (the
words heard) and `subtitle`.

By default only the **clean** clips are listed: none of `other_voice`, `overlap`,
`text_unsure`, `no_speech`, `clipped`; the last line says how many each flag sets aside, and
`--all` lists them too. For a voice in timbre only (`timbre_only` in `cast.json`),
`text_unsure` sets nothing aside. No option hides a clip for its tone or its distance to the
centre (`far_from_centre` included): those are columns to sort on. The clips come closest to
the centre first; `--key calm` (or `neutral`) puts the quietest first, any other key the most
intense first; `--level` keeps one register. The clips are those of one recording (see
[Recordings](#recordings)); `--recording all` lists every recording.

`--volume V` says which volume you search for; without it, you search for the common part. The
lines taken are the general lines of the voice and, with `--volume V`, its lines for that
volume (a line for a volume without numbers of its own takes those of its speaker's general
lines, in the media items it covers). The listing holds only the clips of media items admitted for
that volume (for the common part: the readable ones), and its counts are made on those alone.
For a volume read, or the common part, the listing goes to the screen; for a volume not read
yet, it is written to `build/private/media/candidates/<volume>-<8 hex digits>.tsv` and the
screen keeps the counts and the path. A voice without a line for what you search is refused.

## Emotion scores

`fullcast scout emotion <dub> [--media-items E]` gives each clip of the prepared media items of a dub
the scores of an emotion model: four probabilities, written as the columns `emo_neu`,
`emo_ang`, `emo_hap` and `emo_sad` of the media item's `clips.tsv`. A clip already scored is not
scored again. `--media-items` takes ranges qualified by their source, as for `fullcast scout clips`.

The scores are **a sorting key, never a filter nor a decision**. `fullcast scout candidates
<voice> --key K` puts the highest score of the label `K` maps to in `[emotion.keys]` first (a
key added there sorts with no change of code), the clips without a score last; with no label,
or no score, the relative register (`intensity`) sorts, as before. No clip is hidden or set
aside for its scores, and the owner still hears the emotion: an emotion model is often sure of
itself on a dubbed voice, and wrong.

An engine without the model says so in one line, which also says to rebuild the engine
image to have one ([engine](../../docs/developing/engine.md), section 4) and that the relative register stays
the sorting key; the command then ends with code 0 and writes nothing. A model file that is not
the pinned one is an error, with the line of the model registry.

This model runs a Python file that comes with its weights. Both are pinned, by revision and by
checksum, by the model registry of the engine, which checks them again each time the
model is about to start; the tool loads the model from the registry's folders only, never from
a path given by a request, a setting or a variable.

## Proposals

A proposal says which clips each reference of a voice is made of, so the reference can be made
again the same way. It is for **one voice, one dub group and one destination**: the common
part of `cast.json`, or one volume (`volume`); each part is judged against that destination
(see "The reading boundary"). It lives in one of three places:

- `media/proposals/<voice>.json`: for the common part;
- `media/proposals/<voice>.<vol>.json`: for a volume read;
- `media-store/proposals/prop-NNNN.json`: when it is **hidden**, for a volume not read yet or
  for a voice `fullcast cast show` would not name. The file name carries neither the voice nor
  the volume, which are in the file. When it becomes readable, the next media or scout command
  moves it to `media/proposals/` (a replayed move changes nothing; a different file already
  there is a `reveal_conflict`, and both are kept).

```json
{
  "format": 1,
  "voice": "Ilse",
  "dub": "serie-s1",
  "volume": "vol02",
  "timbre_only": false,
  "refs": {
    "calm": {
      "parts": [
        {"clip": "serie-s1_e01_0000085", "window": [0.85, 2.0]},
        {"clip": "serie-s1_e03_0001210", "window": [12.1, 14.6], "from": 0.2, "to": 2.1,
         "gap": 0.2},
        {"clip": "serie-s1_e04_0000430", "window": [4.3, 7.9]}
      ],
      "why": "steady and low; the last part sets the tone"
    }
  },
  "made": {"calm": {"dub": "serie-s1", "date": "2026-12-21"}}
}
```

`volume` absent: the common part. A part names its clip and the clip's `window` in its media item
(start and end, in seconds: the `start` and `end` columns of the candidates listing); `from` / `to` cut it (seconds into the clip, to stop before
another voice); `gap` is the silence before the next part (default `[reference] gap`; none on
the last part). The parts keep their order: **the last part gives the tone**. `why` is one line,
with no text nor name of a hidden media item. `timbre_only` is `true` once the voice is confirmed
in timbre only. `made` is written by `fullcast scout table`. Unknown keys are refused. One voice
has one dub: changing dub group means a new file.

## Drafts

`fullcast scout draft <voice> [--key calm] [--volume V] [--recording R]
[--target-seconds MIN-MAX] [--replace]` writes the tool's draft of
a voice's ordinary tone in its proposal: a starting point for the `voice-scout` agent, which
edits the same file, and enough for a minor voice. It takes the clean clips (as in
"Candidates": no flag that sets a clip aside) of a `low` or `mid` register, from the media items
admitted for the destination only, lasting `[reference] draft_clip_seconds` and whose text has
at least `[reference] draft_min_words` words of two letters or more. It chooses them **closest
to the voice's centre first** (the `distance` of "Candidates"; a tie, or a clip with no
distance, goes by story order), until the parts and their gaps reach the low end of
`[reference] target_seconds`, skipping a clip that would pass its high end, then lists the
chosen parts **in story order** (the sources in their order in `media/media.toml`, then the
media items, then the start of the clip). The last part must end a sentence: the draft steps back
to the last clip that does. Fewer clips than the target: the draft keeps what it found, and
`fullcast scout table` warns `length_out_of_range`. In timbre only (`timbre_only` in the proposal, else in `cast.json`),
`text_unsure` sets nothing aside, and neither the word count nor the sentence rule applies. The
clips are those of one recording (see [Recordings](#recordings)), so a draft never mixes two.

**Where it writes.** Without `--volume`, the proposal is for the common part of `cast.json`
(`media/proposals/<voice>.json`, from the media items of the volumes read): a voice found in one
volume read is played by every volume, so a person keeps one voice from volume to volume. This
is the default for a volume the owner has read. `--volume V` is for the two other cases only: a
volume past `read_up_to` (the proposal is hidden, in `media-store/proposals/prop-NNNN.json`, and
takes the clips of media items admitted for V), or a voice that really changes at volume V
(`media/proposals/<voice>.V.json`). When the owner reads that volume, the next media or scout
command moves the hidden proposal to `media/proposals/`; its references are then made again for
the common part.

The draft opens the proposal of the voice and destination, or creates it (even when no key
could be drafted: the command says so). A key already proposed is kept: `--replace` drafts it
again; nothing else in the file changes. It refuses with `two_dubs` when the voice's clips are
of another dub group than the keys already made. For a hidden proposal the screen gives counts
and the path only. The last line gives `fullcast scout table` with the proposal's path.

### How long should a reference be

By default a draft aims at `[reference] target_seconds` (8 to 20 s), the range that
`fullcast scout table` checks (`length_out_of_range`). `--target-seconds MIN-MAX` sets the
length aimed at for that one draft only (`8-12`, `20-45`: two numbers in seconds, the low one
above 0 and below the high one; anything else is refused with `bad_target`). The draft stops as
soon as it reaches `MIN`, so the high end only keeps it from passing `MAX`. Nothing else
changes: the same clips, the same order, the same key kept unless `--replace`, the same hidden
store for a volume not read. The setting itself is not touched: a longer draft gets the
`length_out_of_range` warning from `scout table`, which writes its table all the same.

Whether a longer reference reads better is not known: references made by hand once ran 20 to
45 s, the automatic ones about 11 s. The trial is made on real media items, and only the owner's
ear decides it:

1. Two drafts of the same voice under two keys no line of the book reads with, such as
   `trial-short` and `trial-long`: `fullcast scout draft <voice> --key trial-short
   --target-seconds 8-12`, then `fullcast scout draft <voice> --key trial-long
   --target-seconds 20-45`. Each is its own reference in the same proposal.
2. `fullcast scout table <proposal.json>`, then the `fullcast cast add-many` command it prints.
3. `fullcast audition <vol> --voices <voice>`: one reference file and one example per key. Since
   no line uses either key, both examples read the same line of the voice (the longest that
   fits in one take, as `listen.txt` says).
4. A blind `listen` request (`fullcast request new`, see [formats](formats.md), section 13): one
   item per line heard, its two variants the two examples of that line, the short and the long.
   The page plays them in a drawn order, without their labels.

The answer settles the voice's base reference: draft `calm` again at the chosen length
(`--key calm --target-seconds MIN-MAX --replace`). One trial says nothing of the other voices:
repeat it on a few before changing `[reference] target_seconds`.

## From a proposal to references

`fullcast scout table <proposal.json> [--out T]` checks a proposal and writes the table of its
references, one line per part, with the columns `voice`, `key`, `recording`, `from`, `to`,
`part`, `gap`, `timbre_only` and `text_file` (paths relative to the table). The table goes by
default to `build/private/media/tables/<proposal file name>.tsv`, and the text of each part to
`build/private/media/tables/texts/`: they carry names. A part cut with `from` / `to` gets the
words heard inside it; in timbre only, `timbre_only` is `yes` and there is no text. The
destination is the proposal's: there is no `--volume`.

A part whose clip was cut again since (after `build/` was removed, say) under another id takes
the clip of the same media item whose window overlaps its own best, when their common part is at
least `[clips] rematch` of the longer of the two; the command says so and writes the new id in
the proposal.

Refusals (exit code 1, nothing written): `clip_unknown` (no such clip, and none found again by
its window), `voice_without_row` (no line of the voice in `media/speakers.tsv`), `two_dubs`
(parts of another dub group, or keys made on another one), `media_item_not_admitted` (a part of a
media item not admitted for the destination; the message gives the key and the rank only),
`proposal_misplaced` (a hidden proposal in `media/`), `bad_part` (`from` / `to` outside the
clip, a `gap` outside `[reference] gap_min`-`gap_max`, or a gap on the last part),
`two_recordings` (the parts of one reference come from two recordings; see
[Recordings](#recordings)).

Warnings: `part_flagged` (a part's clip carries a flag that sets it aside), `single_part` (one
part only for `calm` or `neutral`), `mixed_levels` (a `low` part in a reference that ends
`high`), `length_out_of_range` (the parts and their gaps, joined, outside
`[reference] target_seconds`), `last_part_no_sentence_end` (the last part's text ends on no
sentence end: choose another), `other_dub_made` (another proposal of the voice, for another
destination, was made on another dub group), `other_recording` (two keys of the proposal come
from different recordings). A part whose clip has no recording says nothing.

Otherwise the table is written, `made` takes the dub group and the date of each key, and the
last line gives the command that reads it: `next: fullcast cast add-many <table>`, with
`--volume V` when the proposal is for a volume. When a warning that `add-many` always turns
into a refusal is there (`last_part_no_sentence_end`), the line says to correct the proposal
and run `scout table` again first, then gives the command. `add-many` cuts each part, joins
them and writes the reference, and judges the reading boundary again on every part, so a table edited
by hand (a clip's path, or a copy of a clip put elsewhere) cannot bring in a media item the
destination does not admit (`media_item_past_volume`, see skills/reference/casting.md, "References cut from an
media item"). For a hidden proposal the screen gives counts and paths only.

## Choosing clips

The rules for choosing the clips of a reference, learnt by listening. The `voice-scout` agent
follows them; so does anyone who writes a proposal by hand. A reference is one voice and one key
of `cast.json` (`calm`, an emotion, a nuance, a `register:<name>`): the engine copies its tone,
its pace and its sound into every line it reads with it.

**The last part gives the tone.** The engine carries on from the end of the reference: put the
clip that best plays the key last, the others before it, in an order that sounds natural. The
last part ends on a whole sentence, heard as written, followed by a real silence; a reference
that ends on a word trailing off or cut short makes the engine start each line with that sound.

**One odd clip spoils the reference.** A strange delivery, a sentence cut in the middle, a word
swallowed, a laugh inside a line: leave the clip out rather than hope the others cover it. Fewer
clean parts are better than more parts with one bad one.

**Stop before another voice.** When another speaker starts at the end of a clip (or a breath of
theirs is heard at its start), cut the part with `from` / `to`, in seconds into the clip, a little
before that voice. `other_voice` and `overlap` flag the clips where the measures found one; a
short voice in the background escapes them, so read `worst_window` too.

**Nothing in the background: no echo, no music, no other voice, no laughter.** The separation
removes most music and noise, not all of it. An echo (a voice-over, a thought, a hall, a
telephone) is not measured by anything: leave out the scenes where the character speaks in their
head or far away, and let the audition make it heard. A clip whose `text` is a sound in brackets,
a song or a shout from a crowd is not speech.

**The calm of a character is their ordinary tone.** `level` (`low`, `mid`, `high`) and
`intensity` are relative to the speaker's own line: a character who shouts most of the time has
a `mid` that is loud, and their `calm` reference is that ordinary loud tone, not a rare whisper.
`--key calm` sorts the quietest first: a start, not a choice.

**One emotion per reference.** Short lines of mixed tones glued together break the voice. Every
part of a reference plays the same key; no calm part among angry ones, no shout in a calm
reference. The `mixed_levels` warning of `fullcast scout table` is the visible case.

**The emotion is heard by the owner; the columns only sort.** The agent cannot listen: it
chooses by the measures and the texts, reading the `text` and the `subtitle` to find the scene.
**The owner listens to the result before a new reference serves**: `fullcast audition <vol>`
plays each reference and a real line of the book read with it (anyone choosing by hand may also
open a clip's `path`, relative to the project folder). `distance`, `intensity` and the scores of the emotion model (`emo_<label>`) put likely clips
first; they never decide, and no option hides a clip for its tone. An emotion model often gives
the same score to everything in a dubbed track.

**A moved voice is still the character.** Emotion takes a voice away from its centre, which is
made mostly of ordinary lines: `far_from_centre` sets nothing aside, and a high `distance` on an
angry or crying clip is expected. Compare such a clip with the character's own calm reference,
not with the centre. A clip far from the centre in a calm scene is more likely another speaker:
check `worst_window`.

**A special register is never blended with the rest.** A spell, a chant, a scream, a whisper,
a disguised voice: a `register:<name>` key, made of that register only, and never mixed into
`calm` or an emotion. The calm reference holds ordinary speech only.

**Severity is not anger.** A stern, solemn or cold line is not an angry one: do not offer one for
the other. When the media items have no clip for a key (the character never gets angry on screen),
say so; the owner chooses a neighbouring key and writes the fallback, never the agent alone.

**The base reference is made of several varied clips.** `calm` (or `neutral`) takes several clips
from different scenes and media items, never one alone (`single_part` warns of it), so the engine
learns the voice rather than one sentence. The whole reference falls within
`[reference] target_seconds` (`length_out_of_range`).

**A minor character's reference that is too short is replaced, not cut again.** Under about
eight seconds, or cut in the middle of a word: choose other clips, or say that the voice has
too little material (the owner may then lend it another voice); never shorten or recut it to
pass.

**One dub per voice.** A voice takes its clips from one dub group, one recording of the actor:
two dubs of the same actor, years apart or in another studio, do not mix. A character whose
voice changes with the story (a child who grows up, a disguise) has a line of the speakers table
per period, and each period its own voice of `cast.json`.

**One person, one voice, from volume to volume.** A character keeps the same voice in every
volume. A change of period of the voice (a child who grows up) follows the cut the adaptation
makes, the media item where the actor or the voice changes, not the character's age in the book.

**The text must be exact.** The text of a part is what is heard in it. `agreement` compares two
transcriptions of the clip, and `text_unsure` flags those that differ; `no_speech` flags words
written where almost nothing is voiced. Prefer clips whose `text_source` is `dub_text` (checked
against the dub's own subtitles), and never correct a text by guessing.

**Timbre only.** A character who never speaks the language of the dub (a creature, a foreign
tongue) cannot have an exact text: their reference is the timbre alone, with no transcription.
The signal comes from `fullcast scout speakers` (a large share of `text_unsure` or `language`
clips). It is proposed, never decided by the agent: the owner confirms it for a main voice.

What each flag says when choosing:

| Flag | Choosing |
|---|---|
| `other_voice` | a window of the clip is far from the speaker's centre: another voice is likely in it; cut it with `from` / `to`, or leave the clip |
| `far_from_centre` | the whole clip is far from the centre: an emotion, or another speaker; never a reason alone to leave it |
| `overlap` | another speaker's subtitle line covers it: two voices at once |
| `text_unsure` | the two transcriptions disagree: the text cannot be trusted (except in timbre only) |
| `no_speech` | words were written where nearly nothing is voiced: likely invented |
| `tight_edge` | little silence at an edge, or an edge too loud: fine inside a reference, not as the last part |
| `clipped` | the sound is saturated |
| `short` | under `min_seconds`: a part may be short, but a reference of short parts only sounds chopped |
| `language` | the language heard is likely not the dub's: a foreign word, a song, or timbre only |

And each column: `level` and `intensity`, the register relative to the speaker's line (to find
the ordinary tone and the strong ones); `distance`, how far the whole clip is from the centre
(to find the most typical clips, and the suspicious ones in a calm scene); `worst_window`, the
distance of its least typical window (another voice for a moment); `agreement`, how well the two
transcriptions match (the trust in the text).

## Training set

`fullcast scout dataset <voice> [--volume V] [--recording R]` writes the training set of a voice, for a LoRA of
the engine: the clean clips of its lines in `media/speakers.tsv` (no flag that sets a clip aside,
as in "Candidates"), with a text, lasting at least `[lora] min_clip_seconds`, from **one dub
group** (the one of the voice's proposal for that destination; with no proposal and lines in
two dub groups, it refuses with `two_dubs`) and from the media items admitted for the destination
only, as a reference: without `--volume`, the media items of the volumes read; with `--volume V`,
those admitted for V. A voice in timbre only has no text to train on: `dataset_needs_text`.
Under `[lora] min_clips` clips or `[lora] min_seconds` seconds, it refuses with
`dataset_too_small` and both numbers. The set keeps to one recording (see
[Recordings](#recordings)): the screen and `dataset.json` give the recording used and the
seconds each recording would give (clean clips with a text).

One clip in `1 / [lora] validation_share`, by clip id, goes to the validation part: the same
clips each time. The set is written under `voices/<voice>/lora/dataset/`
(`voices/<voice>/volNN/lora/dataset/` for a volume): `train.jsonl` and `val.jsonl`, one object
per line, `audio` (the clip, from the work's root), `text` and `duration` (seconds), the form the
engine's official training code reads; and `dataset.json`, what it was made from (dub group,
destination, the table lines used, counts and seconds of each part, the thresholds applied, the
clips and their sha256, and the set's digest, which changes when a clip or a text changes). The
set holds the text of its clips, in a file the owner may open. The screen gives counts, seconds
and the path only; the last line gives the command that trains on it, `fullcast cast train`
(see [casting](casting.md), "Training a LoRA").

## Training a LoRA

The whole path, for a main voice whose references are approved: `fullcast scout dataset`
(the set, above), `fullcast cast train` (a run, resumed where it stopped; it announces its
duration and, at the end, its number of resumes), `fullcast cast compare-lora` (measures
against the noise of two seeds, and a blind listening request for a volume read), then, only
after the owner listened and said yes for one point, `fullcast cast set-lora`. Each is
described in [casting](casting.md), "Training a LoRA", "Comparing with and without a LoRA"
and "Adopting a LoRA".

Limits: the `[lora]` values are provisional (see "Provisional values"); a point trained here is
adopted only once a
comparison holds its current weights; for a volume past `read_up_to` the path stops at the
measures, and nothing is adopted until the owner has read that volume.

## With Claude Code

The `find-voices` skill of the plugin leads this page's chain in a Claude Code session, from
`fullcast media add` to the references made by `fullcast cast add-many`, with the owner's
stops: where the media come from and the rights, the tracks, the volumes, the voice of each
main speaker, and listening before a main voice serves. It launches one `voice-scout` agent
per voice to write the proposals, as "Choosing clips" says, then hands over to the
`cast-voices` skill.

## For other parts of fullcast

Other parts of fullcast (the music, the casting) read the media work through
`fullcast.media` only: **never the folders of `build/media/` directly, never the video.**

- `sources(project)`, `media_items(project, source=None)`: the sources, and each media item with its
  code, volume, dub group, language, the state of each step and its alerts.
- `audio(project, ref, kind)`, `kind` among `voice`, `rest`, `mix`: the path of the track, or
  `None` when its file is not there (not prepared yet, or removed by `media clean`). `rest` is
  the track without voice: two channels at 44 100 Hz. `current` is false once the step that
  made it is out of date (a `--force` not finished, another `separator` in `media.toml`) until
  the media item is prepared again; `separator` names the one that made the track (empty for `mix`
  and for a voice not separated): count it in the digest of anything drawn from it.
- `is_readable(project, ref)`, `is_admitted(project, ref, volume)`, `media_item_volume(project,
  ref)`: the reading boundary of a media item.
- `cues(project, ref, for_volume=...)`, `words(project, ref, for_volume=...)`: the subtitle
  lines and the timed words, only for a volume the media item is admitted for (`None`: the common
  part); otherwise a `MediaError` of code `media_item_not_admitted`. Every other function gives
  numbers, codes, identifiers and paths only, and may be called on a hidden media item.
- `container_can_read(path)`: false on a network path; then `passing_copy(project, path,
  name)` copies the file to `build/media/tmp/<name><ext>` for the length of a `with` block and
  removes it on leaving, whatever happened.
- The worker session offers `media_probe`, `media_extract`, `separate` (pass
  `separator=load_config(project).prepare.separator`), `media_assemble` and
  `media_transcribe`; `fullcast media prepare <source> --steps probe,extract,separate` makes
  only part of the chain.

## Provisional values

These values were not measured on real material, but for the five of `groups` set from one real
media item (see above); each one can be set in `media/media.toml`,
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
| `groups.min_unit_seconds` | `2.0` |
| `groups.pause_seconds` | `0.6` |
| `groups.max_unit_seconds` | `15.0` |
| `groups.link` | `0.55` |
| `groups.loose_link` | `0.7` |
| `groups.min_group_units` | `3` |
| `groups.centre_link` | `0.25` |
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
| `reference.draft_clip_seconds` | `[1.0, 6.0]` |
| `reference.draft_min_words` | `2` |
| `recordings.parts` | `4` |
| `recordings.min_part_seconds` | `60.0` |
| `recordings.link_db` | `1.2` |
| `recordings.floor_weight` | `0.2` |
| `recordings.join_db` | `1.0` |
| `recordings.join_floor_db` | `6.0` |
| `emotion.keys` | `{"anger": "ang", "joy": "hap", "sadness": "sad", "calm": "neu"}` |
| `lora.min_clips` | `200` |
| `lora.min_seconds` | `600.0` |
| `lora.validation_share` | `0.05` |
| `lora.min_clip_seconds` | `1.0` |
| `lora.rank` | `32` |
| `lora.alpha` | `32` |
| `lora.learning_rate` | `0.0001` |
| `lora.passes` | `10` |
| `lora.min_steps` | `200` |
| `lora.max_steps` | `400` |
| `lora.steps_rounding` | `100` |
| `lora.batch` | `1` |
| `lora.accumulation` | `16` |
| `lora.save_every` | `100` |
| `lora.keep` | `4` |
| `lora.slice_steps` | `4` |
| `lora.seconds_per_step` | `13.0` |
| `lora.compare_lines` | `12` |
| `lora.stop_seconds` | `90.0` |
| `lora.warmup` | `30` |
| `lora.workers` | `2` |

`lora.slice_steps` is the number of steps between two marks of a training: how often
`fullcast cast train` notes the progress (`run.json`, one event), about once a minute. It sets
nothing of the training, which is one launch of the official code that goes to its end (see
[casting](casting.md), "Training a LoRA"). A run's steps come from the size of its training set:
`passes` passes over the training part, in steps of `batch` x `accumulation` clips, rounded to
`steps_rounding` and held between `min_steps` and `max_steps`. `lora.stop_seconds` must lie in
`0 < stop_seconds <= 110`, under the time the session gives a release of the card.
