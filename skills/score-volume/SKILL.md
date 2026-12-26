---
name: score-volume
description: Use when a volume should get its music (its chapters laid with tracks of the work's music library), when the music plans of a volume must be written or written again, when a volume is to be produced with its music, or when it should open or close on a theme.
---

# Score a volume

The music of a volume is a plan per chapter, `music/plans/<vol>/<CC>.json`, written by the
`fullcast:music-planner` agent from the text and the owner's sheets; `fullcast` checks the
plans, places the cues on the voice and mixes them. No command chooses a track, and you never
write a plan yourself. The music must be prepared first (`prepare-music` skill: the tracks
taken in, analysed and described). Details: `${CLAUDE_PLUGIN_ROOT}/skills/reference/music.md`;
the agent's rules: `${CLAUDE_PLUGIN_ROOT}/skills/reference/music-guide.md`.

**Before anything:** the plugin folder is `${CLAUDE_PLUGIN_ROOT}`. Read
`${CLAUDE_PLUGIN_ROOT}/skills/reference/setup.md` and do all its checks: the mixes need the engine.

Once per volume. The plans name segments of the text, not instants: they can be written while
the voices of the volume are generated, once its annotations are reviewed (`produce-volume`
skill, up to its generation). With the voices assembled, the dossiers carry the true instants.

**Plain music.** Where `music/music.toml` says `[plans] transitions = false`, the plans take no
transition: every track plays from its start, in one piece, and ends by itself or by a fade. A
fade is then the normal ending: count them in your report, never ask about them. The plans have
no `needs`, and step 5 is skipped.

## Steps

1. **Uses seen in a video source**, when the project has a media source (`media/media.toml`)
   and `[source] follow` of `music/music.toml` is not `never`:
   `fullcast music recognize <source>` finds the tracks heard in its media items and writes the
   context of each media item under `build/private/music/sources/<source>/`. Then launch the agent
   `fullcast:cue-describer` once per media item, with the source and the media item
   (`series-s1 e03`), for the media items of the volumes up to `<vol>` whose uses are not
   described yet, one after the other; pass on its numbers only. Then
   `fullcast music brief <vol>`: writes, under `build/private/music/<vol>/`, the dossier of
   each chapter (`<CC>.md`), the digest of the sheets (`tracks.md`) and the batches of about
   an hour of voice (`batches.json`). It prints the folder and its numbers only: pass them on
   (chapters, tracks, batches). Tracks without a sheet are never laid: if many lack one, ask
   the owner whether to describe them first (`prepare-music`). With `[sheets] described_by =
   "ai"`, ask nothing: write the missing sheets yourself (`prepare-music`, "The light path"),
   then run the brief again.
2. **The plans, batch after batch.** The plans already in `music/plans/<vol>/` are the
   owner's: if there are any, ask the owner which chapters to plan again. Only those chapters
   and the chapters with no plan are planned; every other plan is kept as it is. For the first
   batch of `batches.json`, launch the agent `fullcast:music-planner` with the volume and the
   batch's chapters still to plan (`vol03 01 02 03`), naming the chapters whose plan the
   owner asked to write again, and wait for its final message; then the next batch, and so
   on. The batches run one after the other, never in parallel: each batch sees what the
   batches before it laid, else the same "new" tracks come back in every batch. Never write or
   change a plan yourself.
3. From each agent's final message, pass on to the owner every fade used as an end and every
   reserved track laid (both are the owner's to accept), and gather the `needs`. With plain
   music, the reserved tracks only.
4. `fullcast music check --volume <vol>`, **before** any production: it finds early what
   would stop the chain of `produce`. Its errors go back to the agent, for the chapters
   concerned only; run the check again until it reports no error. An error on a plan kept
   from before (step 2) is put to the owner first: it goes to the agent on their word only.
   Report its warnings in numbers. `mood_opposed` warnings are computed hints, not faults: give
   them to the owner as leads to hear; a plan changes for one only on their word (their pin or
   their sheet). Before the voices are assembled its timed findings are estimated, and marked so:
   an estimated `overlap` or `past_outro` becomes an error once the chapter is assembled, so
   send it back to the agent too. An estimate stays a few seconds off: step 6 checks the
   plans again on the true instants before the mixes.
5. **What is missing.** The `needs` of the plans (a longer return to hold a scene, an entry, a
   stop, a jump to a track's true ending, a cross) go to the `prepare-music` skill, step 6,
   for those tracks only: candidates and a listening are made for the tracks a plan needs,
   never for the whole library. Once the owner kept or refused them, write the dossiers of the
   chapters concerned again (`fullcast music brief <vol> <CC> <CC>...`), launch the agent on
   those chapters, and run `fullcast music check --volume <vol>` again. A plan holds without
   them meanwhile: the mix can go on.
6. **The mixes.** When the voices of the volume are not assembled yet, the chain stops before
   its `music` step, so that a plan right on the estimate but wrong on the true instants never
   stops it after the long generation:
   - `fullcast produce <vol> --until relisten`: the voices generated and assembled, with the
     stops of the `produce-volume` skill (the estimate before the long run);
   - `fullcast music check --volume <vol>` again, now on the true instants: its errors go
     back to the agent, for the chapters concerned only, until it reports no error;
   - `fullcast produce <vol>`: its `music` step mixes the chapters that have a plan with
     cues, and the book is made in stereo.

   A volume already assembled goes straight to the plain `produce`, or is mixed alone with
   `fullcast music render <vol>` before `produce` makes the book again. The way out, while a
   plan is wrong or a transition is to hear again: `fullcast produce <vol> --no-music` makes
   the book of the voice alone; the next plain `produce` mixes again.
7. **Listening.** The owner listens to the volume. Their remarks go through the
   `listening-feedback` skill; a remark on the music of a chapter goes back to the agent for
   that chapter (the owner's words, when they make a rule of the work, in `listening.md`),
   then step 4 and step 6 again.

## Housekeeping

`fullcast music status <vol>` says in numbers which chapters have a plan and a fresh mix.
`fullcast music clean <vol>` lists what can be made again: show the owner that list; only they
decide to remove it, with `--yes`.

## Pinned choices

When the owner wants one track on one scene, pin it before the brief:
`fullcast music pin --volume <vol> --chapter <CC> --segment <id> --track <track>`. A plan
that does not carry it is refused by the check; the agent never moves it.

## Opening and ending on a theme

When the owner wants the volume to open on a theme with an announcement, or to end on one with
the credits: they say which tracks and which words (the tool never chooses a track), and you
write that in `music/bookends.toml` (`${CLAUDE_PLUGIN_ROOT}/skills/reference/music.md`, "Bookends").
Then `fullcast music bookends <vol>`, before step 4 and before the voices are generated: it
writes each bookend as a chapter (text and annotation) and the volume's bookends plan; it
stops, with the line to put there, when a bookend is missing from `[engine] unmerged_chapters`
of `project.toml`. `fullcast music check` then guards the plan: run the command again when it
says stale. `--force` writes over a bookend retouched by hand: only on the owner's word.

## Where the user decides

- What each track is and each transition: the owner says it and keeps or refuses each one in
  the `prepare-music` skill; a plan never takes what the owner has not kept.
- Every fade used as an end, where the plans take transitions: the agent names it, and the owner
  accepts it or asks for another end (a kept stop, a jump to the true ending, through
  `prepare-music`).
- Every reserved track laid: the agent names it with its use, and the owner agrees or not.
- The opening and the ending of a volume: the owner says their tracks and their words.
- A choice of a track for a scene: the owner pins it with `fullcast music pin`; no plan moves
  it.
- What a plan misses (its `needs`) goes back to `prepare-music` for those tracks only; the
  owner keeps or refuses the transitions it proposes.
- The music of the volume as heard: the owner listens to the volume and says what to change.
- Which titles may show: `[titles] shown` of `music/music.toml` is written by the owner alone.

## Local page

The transitions a plan needs are heard in the page, through the `transition` requests of the
`prepare-music` skill. A question of this skill (a fade used as an end, a reserved track)
can go through a `choice` request: follow the request procedure in
`${CLAUDE_PLUGIN_ROOT}/skills/reference/setup.md`. Right after `fullcast request new <file.json>`, run
`fullcast request wait <id>` as a background command, without `--timeout`: the harness tells
you when it ends, the moment the owner submits. Go on with work that does not depend on the
answer, or end your turn saying a request waits in the page; when told, read
`fullcast request show <id> --json` before acting on the answer. Never poll in a loop. Where no
command can run in the background: `--timeout 60`, or the owner's word.
Exit 4 from `request wait`:
the page hides that request (made before `read_up_to` moved): ask in chat, then close it.
Never answer a request for the owner. Past `read_up_to`, or with no volume while it is set, a
request must be `anonymous`. Route pending `fullcast remarks list` entries through
`listening-feedback`. Without the page, keep the same stops and ask in chat.

## Spoiler boundary

`read_up_to` in `project.toml` is the last volume the owner has read. The dossiers hold the
text of the book and the owner's words on the tracks: they live in `build/private/`, never
shown. For a volume past it, what the owner sees (your messages, the agents' final messages
you pass on, a request) is numbers and paths only: chapter numbers, cue places (`cue #2`),
track ids, counts; never a scene, a line, a cue's label nor a plan's `why`. While `read_up_to`
is set, a track is shown by its id, whatever the volume, unless it is listed in
`[titles] shown`; never repeat a title, a file name or a sheet's text.

Never edit the [titles] part of music/music.toml. Only the owner writes it; no sheet, no plan
and no track already laid in a volume read gives that permission.

The agents' own rules are in `${CLAUDE_PLUGIN_ROOT}/skills/reference/annotation-guide.md`, section 2.
