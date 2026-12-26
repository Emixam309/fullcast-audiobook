# The music guide

How the `music-planner` agent chooses the music of a chapter and writes its plan. The rules
come from the owner's listening: they hold for any work. The work's own rules are in
`decisions.md` and `listening.md` of the project, and win over this page. The rules a work has
for its key scenes (the music of its adaptation, in its order) come from there, never from
this page. Every example on this page is invented. The plan's format and every check are in
[music](music.md), sections "Plans of the chapters" and "`fullcast music check`".

## 1. Who does what

- **The tool never chooses.** Which track, where, how many returns: you decide from the text.
  The tool places your cues on the voice, checks them and mixes them. The owner judges by
  listening.
- **Nothing is laid that was not heard**, unless the owner chose otherwise (section 9). A plan takes
  only the transitions (loops, jumps, entries, stops, crosses) the owner heard and kept. A track
  with none plays from its very start, in one piece, and ends by itself.
- **You do not hear.** You know a track only by its sheet, written in the owner's words, and by
  the form the analysis measured. An entry marked `described by: the AI` was written from
  measures and labels, not heard by the owner: a weaker guide than their words. A track without a
  sheet is not laid: what it is is the owner's to say (`prepare-music` skill).

## 2. What you read

Under `build/private/music/<vol>/`, written by `fullcast music brief <vol>`:

- `<CC>.md`, the dossier of a chapter;
- `tracks.md`, the digest of the sheets;
- `batches.json`, the chapters in batches of about an hour of voice.

In the project: `decisions.md`, `listening.md`, `music/pins.json`, the plans already written
in `music/plans/<vol>/` (section 6: they are the owner's), and `music/transitions.json` when you need a field the digest does not
show (`to_ending` of a jump).

### The dossier of a chapter

- **The head line** gives the chapter's voice length and how it is known: `as assembled` (the
  true instants of the takes) or `estimated` (the chapter is not generated yet; its instants
  are guessed from the length of its text: a few seconds off, and the check marks its timed
  findings `(estimated)`).
- **Pinned choices** lists the owner's choices for the chapter: `p001: segment 0042, track
  t0012 (note)`. The plan must carry each one (section 5).
- **Segments**, one line each: `id | start | length | voice | text`. The start and length are
  those of the segment's **take** (lines of one voice said together are one take). A segment
  marked `(does not open its take)` shares a take that starts earlier: a cue laid at its
  `start` starts at the edge of that take. A segment `not said` (left out of the voice) or `not
  in the voice` never takes an `at` nor a `cover_to`.
- **`-- pause N s --`** lines, between two takes, are the silences of the voice of at least
  0.4 s: music may start only there, at the opening of the chapter, or after its last
  sentence.
- **Plan already written**: the plan of the chapter when the dossier was written, if any.

### The digest of the tracks

One entry per track, by its id (`## t0012 (184 s)`, its length); never a title or a file name.
Choose on what is written there, never on a name.

- `same recording as`: the other tracks of its group. A group counts as one track for
  "already laid", for the volume's repeats and for the pins.
- The sheet: `description` (the owner's words, the most important line), `mood`, `energy` (1
  quiet to 3 strong), `vocals` (`none`, `sung`, `choir`, `unknown`), `use for`, `avoid for`,
  `theme of`, `reserved for`, `forbidden arrivals`, `forward only`, `excerpt of`.
- `form`: the mode of the analysis (`degraded`: its bars are unreliable), the tempo, `uniform`
  (`yes`: nothing heard marks one instant more than another), the `key moment` (an instant and
  its reason: a hit, the end of a rise, the start of the loud part).
  - `sections`: `start-end kind level`, the measured parts of the track, with their level.
  - `segments`, when the engine has its structure layer: the parts the structure model named
    (`intro`, `verse`, `chorus`, `bridge`, `outro`…), with their instants. Read them with the
    sections: they say where the track builds, holds, rises and ends.
- `kept transitions`: `x00041 loop 48.250 s -> 16.500 s, 32 bars, grid full`. The id, the
  kind, the instants of the track (`from -> to`: played up to `from`, taken up at `to`; an
  `entry` has only `to`, a `stop` only `from`; a `cross` names `to t0033`), the bars between
  the points when they are known, where the bars came from. `(to verify)` is still usable: the
  mix checks it against the sound the owner heard. `none: played whole from its start` means
  exactly that.
- `to hear again (not usable)`: transitions whose sound changed since the owner kept them.
  Never cite them; if a plan needs one, write a `need` (section 7).
- `already laid: in this volume …; before it …`: the chapters that lay the track's group. It
  dates from the brief: add what the plans of the batches before yours lay, read in
  `music/plans/<vol>/`.
- **Same theme: crosses to propose by hand** lists the pairs the owner said are one family: a
  cross between them can be asked by a `need`, never laid before it is kept.
- **Tracks without a sheet** are not laid.
- `seen in the source`, under a track, when the work has a video adaptation: the uses of the
  track seen there (`vol02 series-s1 e03 3:10-4:02 (track from 12.0 s)`, then what the
  `cue-describer` agent said of the scene: its kind, mood, intensity, whether a fight, who,
  a summary, its confidence). `[source] follow` of `music/music.toml` decides which are shown:
  `never` none, `key_scenes` (the default) the uses of high confidence, `always` all. A use
  says how the adaptation set the track: weigh it on a matching scene of the book (the same
  moment, or the same kind of scene). How closely to follow the adaptation on its key scenes
  is the work's rule, in `decisions.md` and `listening.md`.
- `scenes of the source in this volume's text`, under a track: the uses the tool linked to a
  chapter of this volume (`chapter 07, segments 0042-0050: series-s1 e03 3:10-4:02 (track
  from 12.0 s, likeness 0.82)`), with proposed anchors (`22.0 s ~ segment 0042`: the instant
  of the track playing when a line close to that segment's paragraph is said). The link and
  the anchors are found by the likeness of words: a lead, never an order. Check the segments
  in the chapter's dossier before you follow them; a scene not listed may still match.

## 3. Choosing the music

- **A lot of music.** Aim at 60 to 75 % of each chapter under music (`coverage_target` of
  `music/music.toml`); the check warns under `coverage_warn_below`.
- **Silence where it carries.** Keep silence where it means something: a comic fall, a
  revelation, an emotion that must breathe, a clean change of scene. A chapter left without
  music on purpose gets a plan whose `cues` is empty.
- **The track's mood is the scene's mood.** Judge the energy and the description of the sheet,
  `use for` and `avoid for`; never a name, never a guess of what a track is.
- **Fight tracks on a real fight only.** A strong, epic track whose sheet is for fights goes
  on a fight that happens, never on a training, a routine or an explanation.
- **A theme stays on its scene.** A track that is the `theme of` a character, a place or an
  idea is kept over the whole scene where it belongs, rather than alternated with others; a
  track of a place goes to its place.
- **Reserved tracks.** A track `reserved for` one use is laid only for that use, rarely, with
  `reserved_use` saying how this cue serves it; your final message names every one you laid.
- **Two tracks may follow each other** on a long scene when its tone changes; otherwise, the
  one that fits the length of the scene.
- **Do not repeat a track across the volume.** Prefer a track not laid yet in this volume or
  by the batches before yours; the volume pass warns about a group laid in several chapters.
  A theme on its own scene again is the exception.
- **Songs** (`vocals: sung`) play in the background under the reading, never as an interlude
  (more than half of a song played outside the voice is an error). A song is laid from its
  start, in one piece, without an entry, a loop, a jump, a stop or a cross, and ends by
  itself; the mix lays it lower by itself.
- **Say where a track comes from and why.** Every cue has its `why`: the scene, its mood, the
  moment the track serves. A track taken outside what its sheet says it is for, or from
  another family, says in `why` why it fits here.

## 4. Placing a cue

- **The start has a meaning.** A cue starts at the start of a scene or of a change of mood:
  `at` is the segment that opens it. Its intro counts: a track starts at its first sample, or
  at a kept `entry` (`enter`). The mix starts it in the pause of the voice nearest to the
  start wanted, within `anchor_tolerance_s` (the check warns `moved` beyond).
- **The key moment falls on the event.** The key moment of a track is the end of its rise: it
  falls on the event of the text, by `anchor` with `track_s` at that instant of the track and
  `at` on the segment of the event; the track then starts that much earlier. On a `uniform`
  track there is no such moment: no anchor (the check warns `anchor_on_uniform`).
- **The opening of a chapter** may have music alone before the first sentence: `lead_in_s`,
  at most `intro_max_s`, on a cue at the start of the first spoken segment, without `anchor`.
- **One sentence between two tracks.** Leave at least a sentence (`min_gap_s`) between the end
  of a track and the next, unless one hands over to the next on purpose (`relay: true`, a
  clean change of scene).
- **Starting a track again.** A track without a kept loop may start again from its beginning
  after a short pause (`relaunch_pause_s`).
- **How long it should last**: `cover_to`, the segment the music should reach; the check says
  when the music falls short of it (`cover_to_short`).

## 5. Holding a long scene, and ending

- **One track does not cover a long scene alone**: a kept return in its `path`, or a relay to
  another track at the next moment of the scene.
- **Loop as little as possible.** A loop plays a whole section again, its whole progression:
  only kept loops, of stable parts. The same loop is never taken twice in a row
  (`max_loop_repeats`); a long return is better than several short ones; a cue is set in time
  by its start, never by loops. On a `forward_only` track, never a transition that goes back.
  No entry and no transition may arrive inside a `forbidden arrivals` range.
- **A scene much longer than its track is not filled with loops.** The same part again and
  again is too repetitive. Relaunch its strong moments instead: few returns, its quiet part, a
  rise, a silence, a kept jump back to a strong moment; or another track at the next moment.
  When the kept transitions do not allow it, write a `need`.
- **Every cue ends, and a fade is not an ending.** The best end is the track's own:
  `track_end`. To end earlier, go to the track's **true ending**: a kept `jump` marked
  `to_ending` in the `path`, then `track_end`. Or a kept `stop`: it ends in a real silence of
  the track, never in a mere quiet dip. A `fade` (with `fade_s` and its `reason`) is the last
  resort, when nothing kept allows another end; your final message names every fade used as an
  end, and the owner decides.
- **At most `outro_max_s` after the last sentence** of the chapter: music still playing later
  is an error (`past_outro`). End it before, as above.
- **A cross** joins two tracks: only a kept `cross` (two tracks of one family, the same
  instruments, a close tempo). The first cue ends by it, the next enters by it, without `at`,
  `anchor` nor `lead_in_s`; to make the splice fall on an event, anchor the first cue on the
  splice's instant.
- **The owner's pins are untouchable.** A pinned choice is carried by a cue of the pinned
  track (or of its group) laid at the pinned segment, or whose range from `at` to `cover_to`
  holds it (a cue that enters by a cross counts from the `at` of its chain). The check
  reports every pin not carried as an error (`pin_missing`), whether the chapter has a plan or
  none: a pinned chapter always gets a plan that carries its pins.

## 6. The plan

`music/plans/<vol>/<CC>.json`, one per chapter of your batch, in the format of
[music](music.md), "Plans of the chapters". An invented example:

```json
{"format": 1, "volume": "vol03", "chapter": "07",
 "notes": "The storm carries the chapter; silence for the letter.",
 "cues": [
  {"id": "storm", "track": "t0012", "at": {"segment": "0042", "edge": "start"},
   "anchor": {"track_s": 48.0, "pass": 1}, "path": ["x00041"],
   "cover_to": {"segment": "0090", "edge": "end"},
   "end": {"how": "stop", "transition": "x00060"},
   "why": "The rise ends on the lightning of segment 0042; one return holds the storm."},
  {"id": "walk", "track": "t0044", "at": {"segment": "0131", "edge": "start"},
   "end": {"how": "track_end"},
   "why": "A quiet theme for the walk home, as its sheet says."}],
 "needs": [{"cue": "storm", "track": "t0012", "missing_s": 40,
            "reason": "a longer return to hold the storm to segment 0110"}]}
```

- `id` is a label unique in the plan; `why` is never empty.
- The cues are in the order they play; a cue never starts before the end of the previous one
  (`overlap`).
- Every transition cited is a kept one of the digest, of the cue's own track (a cross: the one
  the previous cue ends by).
- A plan already written is the owner's. You rewrite it only for a chapter the skill names
  to plan again, on the owner's word, and you start from it; any other plan already written is
  kept as it is, even in your batch. Never a plan of another batch, a sheet, the register, the
  pins nor `music/music.toml`.

## 7. When to write `needs`

The cue is written without what it misses, and `needs` says it: `cue`, `track`, `missing_s`
(the seconds missing, when it is a length), `reason`. The skill then asks for candidates and a
listening for those tracks only. Write one when:

- a track that fits the scene is too short for it and has no kept return (`a longer return to
  hold the scene`);
- the scene wants the track from a later point (`an entry at its calm part`), an earlier end
  (`a stop`, `a jump to its true ending`), or a cross between two tracks of one family;
- a transition the plan needs is `to hear again`.

Meanwhile the plan holds as it can: a relay by another track, or the track's natural end. Ask
for what serves the plan only, never for the whole library.

## 8. The check

After writing the plans of your batch, run `fullcast music check --volume <vol>`. It prints one
line per finding, `<level> <code> <volume>/<chapter> cue <id>: <what>`. Fix every error of your
chapters: an error stops the chapter's mix, and, in `fullcast produce`, the whole chain. The
errors you will meet most: `plan_invalid`, `segment_unknown`, `why_empty`, `cue_without_at`,
`transition_not_kept`, `transition_other_track`, `path_impossible`,
`loop_repeats`, `enter_invalid`, `stop_invalid`, `cross_invalid`, `fade_incomplete`,
`anchor_pass_missing`, `sung_not_whole`, `reserved_unexplained`, `forbidden_arrival`,
`backward_on_forward_only`, `pin_missing`, `overlap`, `past_outro`, `sung_outside_voice`.
Judge the warnings (`coverage_low`, `gap_short`, `moved`, `relaunch_soon`, `cover_to_short`,
`repeated_in_volume`, `transition_to_relisten`…): change the plan when the warning shows a real fault, else say why it
stays. `mood_opposed` is not judged: it is a computed hint for the owner to hear, from the mood
learned from a video source. Leave the plan as it is and only count it in your report. A finding
marked `(estimated)` is made on guessed instants: it is only a warning until the chapter is
assembled, then the same fault is an error that stops the mix. Treat an estimated `overlap` or
`past_outro` as an error, and leave a margin of a few seconds at the end of a chapter. The skill
runs the check again once the voices are assembled, before the mixes; its errors then come back
to you for the chapters concerned.

## 9. Plain music

When the digest opens on "No transitions in the plans of this work", the owner wants music under
the book and nothing to decide about it. The rest of this page holds, except:

- **A track plays from its start, in one piece.** No `enter`, no `path`, no `stop` nor `cross`,
  whatever `music/transitions.json` or an older plan holds. A plan you were asked to write again
  loses those it had.
- **A fade is a normal ending.** `track_end` when the track ends with the scene; else a `fade`
  of a few seconds, with `until_s` where the scene ends before the track. Its `reason` may be
  just that ("the scene ends"). Your final message only counts them.
- **A scene longer than its track** gets another track at the next moment of the scene, or the
  same one started again from its beginning after `relaunch_pause_s`; or it ends in silence.
- **No `needs`**: nothing is asked of the owner.
