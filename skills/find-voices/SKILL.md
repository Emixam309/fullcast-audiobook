---
name: find-voices
description: Use when the owner has videos or long recordings (episodes of a dubbed series, a film, an interview) from which to take the voices of a fullcast volume, and the subtitles name who speaks; or when the lines of such recordings name nobody (subtitles without names, none at all, or a recording of a single voice); or when they ask to analyse a media item to find the voice of a character.
---

# Find voices in media

A dubbed series already gives most characters a voice. This skill goes from a folder of
media items (the episodes of a series, a film, a video) to reference recordings: `fullcast` reads the tracks, separates the voices from the
music, transcribes, cuts every line of each speaker the subtitles name and measures it; the
`voice-scout` agent chooses the clips of each reference; the owner listens and decides. The
references then follow the `cast-voices` skill. Details: `${CLAUDE_PLUGIN_ROOT}/skills/reference/media.md`
(how to choose clips: its section "Choosing clips").

**Before anything:** the plugin folder is `${CLAUDE_PLUGIN_ROOT}`. Read
`${CLAUDE_PLUGIN_ROOT}/skills/reference/setup.md` and do all its checks: preparing media items and cutting
clips need the GPU and the engine.

**The GPU, one job at a time.** `fullcast media prepare`, `fullcast scout clips` and
`fullcast cast add-many` go through the worker and take the card through the GPU lock and the
guard. Never run two of them at once, nor one of them beside a `fullcast produce`, a
`fullcast audition` or a `fullcast cast add`. `fullcast` waits on its own for other GPU jobs:
when the card is taken (another job, a game), the command waits or pauses and resumes alone;
never stop the other program, and never change the guard on the owner's behalf.

## Steps

1. **Where the media come from, and the rights.** Before the first command, ask the owner
   where these videos come from and whether they have the rights to use the voices of these
   recordings: the voice of an actor taken from a commercial work is not theirs, and this tool
   gives no right (`${CLAUDE_PLUGIN_ROOT}/skills/reference/media.md`, "Rights"). Write their answer in
   `decisions.md` (where from, under which rights). When `decisions.md` already holds it for
   these media, say it back in one line and do not ask again. Then
   `fullcast media add <name> <folder>`: it records the source and says whether the engine
   can read the folder (a network drive is read through a copy, which costs room and time:
   tell the owner what it says). `--story other` only for a source that tells nothing of the
   book (another work where voices are borrowed), and only when the owner says so. An
   audiobook the owner has (a narrator playing roles) is declared with
   `fullcast media add <name> <folder or files> --audiobook`: one media item a chapter, nothing
   separated, no subtitle track to confirm, and `scout groups` tells the roles apart
   (`${CLAUDE_PLUGIN_ROOT}/skills/reference/media.md`, "An audiobook as a source").
2. **Tracks and volumes.** `fullcast media tracks <source>` shows the tracks of each media item
   and the ones chosen. The owner confirms the dubbed track and the subtitle track that names
   the speakers (chosen by language and title, never by rank). A wrong or refused choice is
   corrected in `media/media.toml`: the choosers `[source.audio]` and `[[source.subtitles]]`
   (language, `title_includes`, `title_excludes`, `role`), or `audio_stream` /
   `subtitle_streams` on one media item, then `fullcast media tracks <source>` again
   (`${CLAUDE_PLUGIN_ROOT}/skills/reference/media.md`, "Declaring a source"). Then the owner says which
   volume each media item covers: `fullcast media assign <source> <media_items> <vol>`. A media item
   that covers the end of one volume and the start of the next is tied to the last volume it
   covers.
3. **Prepare.** `fullcast media prepare <source>` extracts, separates and transcribes. It is
   long and takes the card through the lock and the guard: run it in the background, alone
   (see above), and follow it with `fullcast media status <source>`, which also gives the room
   taken on disk. Cut or paused, the same command resumes where it stopped.
4. **Speakers.** `fullcast scout speakers <dub>` lists the speakers of the subtitles with their
   numbers of lines and adds their lines to `media/speakers.tsv`. Propose which voice of
   `cast.json` each speaker is (`voice`), which spellings are the same speaker (`aliases`), and
   which lines to leave out (`use = no`: a crowd, a sign, the inner voice of another actor).
   The owner confirms the voice of every main speaker; write what was decided with
   `fullcast scout speakers <dub> --set <id> voice=<voice>`. A character whose voice changes
   along the adaptation (a child who grows up, another actor) gets one line per range of
   media items (`media_items`), each with its own voice of the book: a person keeps one voice from
   volume to volume, and a change of period follows the cut the adaptation makes, not the
   character's age in the book. **For a volume past `read_up_to`**, never read the plain
   listing: run `fullcast scout speakers <dub> --volume <vol>`, which prints counts and the path
   of its private file (`build/private/media/speakers/<dub>-<vol>.tsv`: one row per speaker with
   its line `id`, its lines and seconds). Number the voices as the `cast-voices` skill does (its
   "New voices past the boundary"): in `build/private/<vol>-new-voices.md`, each voice the
   volume needs gets a label `new-01`, `new-02`... with its real name, the speaker line `id`
   proposed for it and its number of lines. Show the owner only the labels, the line ids and the
   numbers; the owner decides the main voices and confirms their speaker from those labels. A
   `--set` that names a voice goes in a file under `build/private/`, run in the shell it is
   written for; so does `fullcast scout speakers <dub> --add <speaker> --volume <vol>` (a line
   for a speaker of that volume), which names a speaker.
5. **Clips.** `fullcast scout clips <dub> --voice <voice>` (or `--all`, or
   `--speaker <id>`) cuts and measures every line of the chosen speakers. Past the boundary,
   use `fullcast scout clips <dub> --speaker <id>` with the line ids of the private file, or
   `--all`: `--voice <voice>` names a voice. It takes the card:
   alone, as in step 3. The screen gives counts. Then run `fullcast scout speakers <dub>` again
   (with `--volume <vol>` past the boundary): it now gives the signals of each line, "the voice
   moves away" and "timbre only?"; read them before launching the agents. For a long source
   (an audiobook, a series), `fullcast scout recordings <source>` then tells which parts share
   one recording: a voice keeps to one, the main one unless the owner chooses another.
6. **Proposals.** `fullcast cast check <vol>` lists the keys the volume needs of each voice.
   Launch one `voice-scout` agent per voice, with the work folder: `"<voice> <vol>"` for a
   volume read; past the boundary, its label and the private file instead
   (`"new-03 <vol>, voice in build/private/<vol>-new-voices.md"`), never its name. They
   read the candidates (`fullcast scout candidates`), write the voice's proposal and have
   `fullcast scout table <proposal.json>` check it. The proposal starts from
   `fullcast scout draft <voice>`: for a volume read, without `--volume` (the common part,
   played by every volume); with `--volume <vol>` past the boundary, or for a voice the owner
   decided changes at that volume. They do not take the card, so several run
   in parallel. Read each final message: the table's path, its destination, the keys that found no clip, a
   proposal of timbre only. Timbre only (a character who never speaks the dub's language):
   confirm it yourself for a minor voice; for a main voice, the owner decides.
   When references by emotion are wanted, run `fullcast scout emotion <dub>` before the agents
   read `scout candidates` (it takes the card: alone, as in step 3). Its scores only sort the
   clips (`--key`), never filter or decide: the model is often wrong on a dubbed voice, and the
   owner's ear decides the emotion (`${CLAUDE_PLUGIN_ROOT}/skills/reference/media.md`, "Emotion scores").
7. **References.** `fullcast cast add-many <table>` makes the references from each table, one
   at a time (it takes the card), for the destination of its proposal, which the agent's final
   message gives. For a volume read (up to `read_up_to`), the proposal is for the common part
   and the command goes without `--volume`: the voice is then found again in every following
   volume, as a person keeps one voice from volume to volume. For a proposal made for a
   volume, use `fullcast cast add-many <table> --volume <vol>`: past the boundary, always with
   `--volume <vol>` (the output stays private); for a volume read, only for a voice the owner
   decided changes at that volume. When the owner reads such a volume, its proposal moves to `media/proposals/`
   and its references are made again without `--volume`. Read its summary: a refused row goes
   back to its `voice-scout` with the reason. Past the boundary the screen numbers the
   references `001`, `002`... in the order of the table, and the private file it names gives
   each one's table line and reason: the line's `voice` is the name behind a label of
   `build/private/<vol>-new-voices.md`, so send that agent its label, the private file's path
   and the number, never the reason's text.
8. **Listening and approval.** From here, follow the `cast-voices` skill and its stops:
   `fullcast audition <vol>`, the owner listens, approves or refuses with a remark. The owner's
   listening is required for every main voice and the narrator before its references serve:
   never approve for them. A refusal sends its remark back to the `voice-scout` of that voice.
9. **A LoRA, later, for a main voice that deserves it.** Only once its references are approved,
   and when the owner asks for it or agrees. `fullcast scout dataset <voice>` makes its
   training set from its clean clips (refused under a minimum, with the figure). Then
   `fullcast cast train <voice>`: tell the owner the duration it announces before it runs; it
   takes the card for long, alone (see above), and resumes where it stopped. At the end it
   gives its number of resumes: when it is not zero, say it back to the owner. Then
   `fullcast cast compare-lora <voice> <vol>`, for a volume read: measures against the noise
   of two seeds, and a blind listening request (one item per line, the variants unnamed). The
   owner listens; a gap under the noise proves nothing. Only after the owner's yes for one
   point, `fullcast cast set-lora <voice> <point folder>`: it refuses a point no comparison
   holds, and withdraws the voice's approval, so the owner hears it again
   (`fullcast audition <vol>`) and approves it. A LoRA adopted for a voice serves all its
   volumes, as a person keeps one voice from volume to volume; `--volume <vol>` only for a
   voice the owner decided changes at that volume. `set-lora` changes only the pointer in
   `cast.json`: no LoRA or reference folder is moved or removed. **For a volume past
   `read_up_to`**, the path stops at the measures: `compare-lora` makes no listening request,
   and nothing is adopted until the owner has read that volume.

### When the lines name nobody

A source whose subtitles name no speaker (or that has none) has no speakers to list: steps 4
and 5 change, the rest stays.

- **Groups.** After step 3, `fullcast scout groups <dub>` groups the voices heard, media item by
  media item, then across media items, and adds a line `group-NNNN` per group to
  `media/speakers.tsv`. A group is the tool's guess, never a finding: say it so to the owner.
  It does not take the card. A group heard only in media items past `read_up_to` is a count.
- **The owner names each group.** In the Media voices of the page, or, without
  the page, by listening to the clips of `build/media/dubs/<dub>/groups/<group>/` (one `.wav` per clip, played
  one by one, never joined). Never name a group yourself from what you guess. Their gestures:
  name it (free text, or a voice of the book), join it to another group (same voice), flag two
  voices mixed, discard it. In chat, write each one with
  `fullcast scout speakers <dub> --set group-NNNN label=<text>` (and `voice=<voice>`), `same_as=<group>`,
  `split=yes` or `use=no`. A free text stays a label: you then tie it to a voice of `cast.json`
  (`voice=`), with the owner's agreement for a main voice. A group flagged two voices mixed is
  grouped again, tighter, at the next `fullcast scout groups <dub>`.
- **To listen to again.** A named group whose tie the next run doubts is marked `recheck`: its
  name stays. The owner listens again and confirms (`recheck=` emptied); never confirm it for
  them, and never move a name to another voice in silence.
- **Clips.** Then `fullcast scout clips <dub> --voice <voice>` (step 5) takes a named group as it
  takes any line, and the steps go on from step 6.

To free room once the media items are done with, `fullcast media clean <source> [media_items]`
removes their `mix.flac` (more with `--rest` or `--all`) at once, with no dry listing and no
`--yes`: first show the owner the rooms of `fullcast media status <source>` and what would go,
and run it only if they decide so.

## No silent fallback

A key with no fitting clip, a voice with too little material, a character the adaptation never
shows: tell the owner, per voice, what is missing and how many lines it reads, and give the
options. Never put another voice or another emotion in its place on your own.

- **A minor character with too little material** (a reference would be too short or cut in a
  word) borrows another voice (`same_as` in `cast.json`), only with the owner's agreement.
  Rare minor characters, who never meet, may share one voice, with the owner's agreement too.
- **A character absent from the adaptation** takes the voice of a minor character of the
  adaptation first, else of a source declared `story = "other"`; only with the owner's
  agreement, and never the narrator's voice for a child or a main character.
- **A key missing** (an emotion the adaptation never plays): another key or another voice is a
  fallback; it is written after the owner chose it, as the `cast-voices` skill says.

## Where the user decides

- The owner says where the media come from and whether they have the rights to use the voices
  of these recordings; asked before the first command, written in `decisions.md`.
- The owner confirms the dubbed track and the subtitles shown by
  `fullcast media tracks <source>`.
- The owner decides which volume each media item covers, written with `fullcast media assign`.
- The owner confirms the voice of each main speaker in `media/speakers.tsv` (main characters
  of `characters.json`).
- The owner names each group nobody named (`fullcast scout groups`), in the Media voices of the page or by
  listening to its folder, joins, flags or discards it, and confirms a group to listen to again.
- The owner decides timbre only for a main voice (for a minor voice, the skill confirms it).
- Every reference of a main voice: the owner listens and approves, through the `cast-voices`
  skill and its stops.
- Adopting a LoRA is the owner's decision: `fullcast cast set-lora` only after the owner
  listened to the blind comparison and said yes for that point.

## Local page

When the owner uses the page, listening and approval go through its Voices tab: the owner hears
each reference and its example line there, approves or refuses with a remark, and the tab
records the approval. Make the requests as the `cast-voices` skill says, following the request
procedure in `${CLAUDE_PLUGIN_ROOT}/skills/reference/setup.md`. Right after
`fullcast request new <file.json>`, run `fullcast request wait <id>` as a background command,
without `--timeout`: the harness tells you when it ends, the moment the owner submits. Go on
with work that does not depend on the answer, or end your turn saying a request waits in the
page; when told, read `fullcast request show <id> --json` before acting. Never poll in a loop.
Where no command can run in the background: `--timeout 60`, or the owner's word.
Route pending `fullcast remarks list` entries
through `listening-feedback`. A refusal's remark goes to the `voice-scout` of that voice.
Without the page, keep the same stops and ask in chat: give the paths of the files to hear (the
audition's folder, or a clip's `path` from the candidates) and wait for the owner's answer.

## Spoiler boundary

`read_up_to` in `project.toml` is the last volume the owner has read. A media item tied to a
later volume, or tied to none (outside a source declared `story = "other"`), is hidden: speaker names, lines, track titles and file names of
its media items are story. For a hidden media item or an unread volume, what the owner sees is
numbers and paths only: counts, identifiers (`spk-0004`, `serie-s1:e05`) and paths. Never copy
a name or a line from such a media item into a message, a question, `decisions.md` or a file
outside `build/private/`. The commands already hide them: `fullcast scout speakers`,
`fullcast scout candidates` and `fullcast scout table` give counts and paths, and write the
details under `build/private/`. Never open `media-store/` (the hidden store: nothing in it is to
be read or quoted), nor the media items' files and subtitles. A command line that would name a
hidden speaker or voice goes in a file under `build/private/`, run in the shell it is written
for. Give each `voice-scout` its volume: it reads only the media items admitted for that volume.

This rule holds for the prompts of agents too, and for everything you write in the
conversation: past the boundary, an agent's prompt carries a label (`new-03`), a volume and a
path under `build/private/`, never a voice's name, a speaker's name or a line.

The agents' own rules are in `${CLAUDE_PLUGIN_ROOT}/skills/reference/annotation-guide.md`, section 2.
