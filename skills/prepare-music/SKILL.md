---
name: prepare-music
description: Use when the owner brings music for a work (a folder of tracks to lay under the narration), adds tracks to it, says what a track is, or when the plans of a volume need loops, entries, stops or crossings of a track that the owner has not heard yet; or when they want loops or transitions of their tracks for something that is not a book.
---

# Prepare the music

The music of a work is a library of tracks the owner owns, described in their words, and a
register of the transitions (loops, jumps, entries, stops, crossings) they heard and kept.
`fullcast` takes the tracks in, measures their form, proposes transitions and makes the sounds
to hear; the owner says what each track is and keeps or refuses each transition. No command
chooses a track: the plans of a volume come later, with their own skill. An owner who only
wants plain music under their book takes the light path (below): they say where the tracks are,
and that is all. Details:
`${CLAUDE_PLUGIN_ROOT}/skills/reference/music.md`.

**Before anything:** the plugin folder is `${CLAUDE_PLUGIN_ROOT}`. Read
`${CLAUDE_PLUGIN_ROOT}/skills/reference/setup.md` and do all its checks: `analyze`, `candidates`,
`extract` and `ask` need the engine (`analyze` also the GPU).

Once per work, then at each new batch of tracks.

## Steps

**Naming a track to the owner** (the labels, question and `facts` of a request, or chat): its
title, then its id, as `Title of the track (t0001)`. The title is the `title:` line under
`detail:` of `fullcast music show <track>`. Without that line, the id alone: the catalogue has no
title, or it is closed (while `read_up_to` is set, a track not in `[titles] shown`, see Spoiler
boundary): never take it from the private file, and never edit `[titles]`.

1. `fullcast music init`: makes `music/` and `music/music.toml`. Ask the owner where their
   tracks are, and remind them to use only music they have the rights to; write each folder
   or file as a `[[tracks]]` table (`path`, outside the project) of `music/music.toml`.
   In the same message, ask once, plainly, which path they want:
   - **light**: plain music. You describe the tracks from what the tool measures and from their
     labels; each plays from its start and ends by itself or by a fade; they have nothing to
     listen to;
   - **full**: they hear and describe each track, and keep or refuse the loops and the
     transitions the plans may take.

   Write the answer in `music/music.toml`: light is `[sheets] described_by = "ai"` and
   `[plans] transitions = false`; full is `"owner"` and `true`. The two keys are independent: an
   owner may want one without the other. A `music.toml` that was there before you came is on the
   path its keys say (without them, full): never ask again, change a key only on the owner's
   word. With `described_by = "ai"`, "The light path" replaces steps 4 and 5; with
   `transitions = false`, there is no step 6 or 7.
2. `fullcast music add`: takes the tracks in, known by their content, each with an id
   (`t0012`). Pass its counts on to the owner (files found, read, new tracks).
3. `fullcast music analyze --all` (or the tracks the owner keeps, by id): the form of each
   track (beats, sections, repeats). Loops and entries are proposed from segments of
   structure only when the engine has its optional structure layer; without it the
   candidates are much poorer: say so once in one sentence, and send the owner to
   `${CLAUDE_PLUGIN_ROOT}/docs/developing/engine.md`, section 4. Never install or build it yourself.
   Optional second passes, on the GPU and longer: `fullcast music analyze --all --vocals`, for
   the hint of which tracks are sung, and `fullcast music analyze --all --instruments` (a large
   model), for the instruments heard and the tracks that sound close. Without the GPU,
   `fullcast music analyze --all --variants` seeks the same melody in other tracks (another
   key, other instruments, another moment). With usages of a video source, run an analyze pass
   again once `fullcast music brief` has linked the scenes: the tracks' mood is learned from them.
4. **What each track is.** The owner describes their tracks after hearing them; ask for them
   in batches (about ten tracks), one `listen` request per batch, one track per item. For
   each track, `fullcast music extract <track> --from <s> --to <s>` makes a passage of about
   30 s (pick it from `fullcast music show <track>`: its key moment, or its first loud
   section) and prints its path: the item's one variant, labelled with the track's name (above), with
   `"select": "none"` and a question such as "What is this track, and what is it for?". The
   owner's remark is the description. The owner may also hear the whole track in the page.
   When you describe a track to them (the item's `facts`, or chat), you may cite the computed
   hints of `fullcast music show` as what the tool measures, to be confirmed by ear ("the tool
   hears: piano, strings; close to t0031"). A close track is a lead for replacing or
   describing a track, never a question to ask.
5. **The sheets, on the owner's word.** Write `music/sheets/<track>.json` (`format` `1`) from
   what the owner said: `description` in their words, and only the fields they gave or
   plainly meant (mood, energy, vocals, the theme of whom, reserved for what, use for, avoid
   for, same theme as). Ask in chat when a field is unclear. Never fill a sheet from an
   automatic label: not from a file's tags, title or folder, not from the analysis or its
   hints, not from a guess of yours. A track the owner set aside keeps no sheet (no
   description; their answer to a question below is still written). `fullcast music check` then reads every sheet; fix what it reports with the owner.
   **What the hints ask.** A likeness is a candidate to hear, never a finding:
   - an open twin, or a variant marked `to ask` (`twins`, `same melody` of
     `fullcast music show`), is one item of a `choice` request, once per pair: one item per pair of
     recordings, whatever the measure that found it (a pair both twin and variant is one
     question; the copies of a recording, `same_as`, show the same pair: ask it once). A
     variant not marked is never asked: tell the owner that `fullcast music show` lists
     them, for whoever wants to hear them. When `show` counts others `to ask` past the five
     it lists, run it again once the answers are written. Two `variants` (`fullcast music extract`),
     each labelled with its track's name, `"other": false`, options `same_theme`, `same_recording`,
     `different`. For a variant, so that the melody is heard: 30 s from `at_s` and from
     `other_at_s` (in the hints; `show` says them), or up to the track's end, and the
     transposition in the item's `facts`. For a twin only: the first 30 s of each track, or all
     of a shorter one (the likeness is measured on the first minute);
   - a track heard as probably sung, or as a voice with few words, of whose `vocals` the owner
     said nothing: a `choice` item too, options `none`, `sung`, `choir`, `"other": false`, one
     extract where the voice is (outside the passages `without singing`), labelled with the track's
     name;
   - before asking, `fullcast request list`: never ask again what a request not closed holds;
   - only their submitted answer changes a sheet: `same_theme` -> `same_theme_as`,
     `same_recording` -> `same_as`, `different` -> `distinct_from` (kept as refused, never
     asked again), the vocals word -> `vocals`. Add to the sheet, never replace its other
     fields. Of a pair, one sheet only: the one that exists, else a new sheet for the first
     track of the pair, holding only `format` and that answer (likewise for `vocals` without a
     sheet). Skipped, nothing is written. Then `fullcast request close`.
6. **Transitions, only for the tracks a plan needs.** A plan of a volume lays a track and
   says what is missing (a longer return to hold a scene, an entry, a stop): candidates and a
   listening are made for those tracks only, and for the tracks the owner names. Never ask
   for candidates of the whole library: twenty transitions for each of many tracks cannot be
   heard. For those tracks:
   - `fullcast music candidates <track> <track>...` proposes the transitions their form
     gives (state `proposed`); a track poor in candidates is completed with
     `fullcast music propose` from the points `fullcast music show <track>` lists.
   - `fullcast music ask <track> <track>...` makes the sounds and one `transition` request
     per track, transitions in the order of the track. Tell the owner the request ids and
     how many transitions each holds.
   - The owner hears them in the page and, for each, can keep or refuse it; the reason for a
     refusal is optional. Never ask the owner to describe defects.
   - `fullcast music record` files the answers in `music/transitions.json`; a refusal is
     never proposed again, a skipped transition comes back at the next `ask`.
7. `fullcast music check --sounds`: the kept transitions are verified against the sounds the
   owner heard. A transition to hear again goes back to the owner with `fullcast music ask`.
   The owner may hear a decided one again with `fullcast music reopen <transition>`.
8. Done when `fullcast music check` reports no error and every transition asked is answered.

## The light path

What the two keys of `music/music.toml` change. Nothing here asks the owner to listen.

**`[sheets] described_by = "ai"`: you write the sheets.** After step 2:

- Run `fullcast music analyze --all`, then `fullcast music analyze --all --vocals` (a song is
  laid lower), then `fullcast music analyze --all --instruments` (it downloads a model of 346 MB
  the first time: name it in the question of step 1, and leave this pass out if they say no).
- For each track without a sheet, read `fullcast music show <track>` and write
  `music/sheets/<track>.json` with `"described_by": "ai"`: the mark says the owner did not hear
  it. `description`, `mood`, `energy`, `use_for` and `avoid_for` come from the form, the hints
  (loudness, attacks, instruments, mood, close tracks) and the file's labels (title, album,
  folder); `vocals` is `sung` for `probably sung`, `none` for `not sung`, else left out;
  `theme_of` only when the title says it. Leave out what neither the measures nor the labels
  say, and every field that is the owner's to decide (`reserved_for`, `forbidden_arrivals`,
  `forward_only`, `grid`, `same_theme_as`, `same_as`, `excerpt_of`, `distinct_from`).
- Ask nothing: no `listen` request, no twin, no variant, whatever `show` marks `to ask`. Tell the
  owner how many tracks are described, and that they may correct any of them.
- `fullcast music check` lists the tracks still without a sheet in
  `build/music/check/sheet_missing.txt`, without a warning.

**The owner's words win.** When the owner says what a track is, write it in its sheet and remove
`described_by`: the sheet is theirs from then on. Never write over a sheet without that mark.

**`[plans] transitions = false`: plain music.** No candidates, no `fullcast music ask`, no word
of the structure layer. The plans take none; `score-volume` needs nothing more from you.

**Changing later** is changing a key, and loses nothing. Back to the owner's descriptions,
`fullcast music check` counts the sheets they have not heard (`sheet_not_heard`): step 4 for
those, and your sheet stands until they answer. The transitions kept before stay in the
register, and a plan that already takes one still plays it.

## Music without a book

For a game, a film, or any project of the owner that is not an audiobook. In the folder they
name, which belongs to no work, `fullcast music init --alone` replaces step 1 (never run it in a
folder they did not name), and the question of light or full is not asked. Then steps 2 and 3, and
steps 6 and 7 for the tracks whose transitions the owner wants: they name them, no plan does.
Steps 4 and 5 only if they want sheets. Titles show there. Tell them where the result is:
`music/transitions.json`, whose points are samples of `build/music/decoded/<track>.flac`
(`${CLAUDE_PLUGIN_ROOT}/skills/reference/music.md`, "Music without a book"). A command that needs a book
refuses in one line: do not work around it.

## Transitions decided elsewhere

When the owner already has loops or crossings decided with another tool or in an earlier
project, bring them in from a table rather than asking again:
`fullcast music import <table> --dry-run` first, then, on the owner's agreement with its counts,
`fullcast music import <table>` (the table's columns: `${CLAUDE_PLUGIN_ROOT}/skills/reference/music.md`,
"Importing transitions decided elsewhere"). Each row carries the owner's own state, written as
it is; never set one yourself. A kept row is not yet verified: with its sound heard,
`fullcast music check --sounds` judges it by tolerance only, and a failed one is heard again;
without that sound, it stays to verify.

## Where the user decides

- Where the tracks are: the owner says which folders the `[[tracks]]` tables name, and uses
  only music they have the rights to.
- The path, light or full: the owner is asked once, at step 1, and may change it at any time.
- What each track is (its description, the theme of whom, reserved for what, sung or not):
  the owner says it; a sheet holds only their word, or is marked `described_by` `ai`.
- The families of tracks (same theme, same recording, or different): the owner hears the two
  and says; a computed likeness decides nothing.
- Which tracks get candidates and a listening: only those a plan needs, or those the owner
  names; the owner decides any other.
- Each transition: the owner keeps or refuses it in the page; nothing else decides, not the
  facts of the request (bars, articulation), not a check passing.
- Which titles may show: `[titles] shown` of `music/music.toml` is written by the owner alone.

## Local page

The descriptions go through `listen` requests (step 4), what the hints ask through `choice`
requests (step 5); the transitions through the `transition`
requests that `fullcast music ask` makes, answered in the Tracks of
the page. With the page, follow the request procedure in
`${CLAUDE_PLUGIN_ROOT}/skills/reference/setup.md`. Right after `fullcast request new <file.json>` for a
`listen` request, run `fullcast request wait <id>` as a background command, without
`--timeout`: the harness tells you when it ends, the moment the owner submits. Go on with work
that does not depend on the answer, or end your turn saying a request waits in the page; when
told, read `fullcast request show <id> --json` before writing any sheet. Never poll in a loop.
Where no command can run in the background: `--timeout 60`, or the owner's word.
Exit 4 from `request wait`:
the page hides that request (made before `read_up_to` moved): ask in chat,
then close it. Never answer a request for the owner. Route pending `fullcast remarks list`
entries through `listening-feedback`. Without the page, keep the same stops: give the
extracts' paths in chat and ask for the description of each track there; a transition is
heard only in the page, so its requests wait for the owner.

## Spoiler boundary

`read_up_to` in `project.toml` is the last volume the owner has read. A track belongs to no
volume, but its title, file name, folder, path and the text of its sheet count as story: while
`read_up_to` is set, what the owner sees of a track not listed in `[titles] shown` is numbers
and paths only, its id first (`t0012`). `fullcast` already does so (`fullcast music show`
writes the rest under `build/private/` and gives the path); never repeat a title, a file name
or a sheet's text of such a track in chat, in a request or a file outside `build/private/`.
The `listen` and `choice` requests of steps 4 and 5 carry no volume: with `read_up_to` set
they must be `anonymous`, with no word of the story, and a track not in `[titles] shown` labelled by
its id alone. On the light path, read the closed title of a track in the private file `show`
names, with the file-reading tool, only to write its sheet: the sheet then says a mood and a use
in plain words, never the title, nor a name or an event it tells. When the owner
finds an id hard to follow, tell them they can list it in `[titles] shown` themselves.

Never edit the [titles] part of music/music.toml. Only the owner writes it; no sheet, no plan
and no track already laid in a volume read gives that permission.

The agents' own rules are in `${CLAUDE_PLUGIN_ROOT}/skills/reference/annotation-guide.md`, section 2.
