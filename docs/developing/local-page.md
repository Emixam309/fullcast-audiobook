# The local page

`fullcast ui` starts a small web server on your own computer and opens a page in your browser
where you follow a production, act on it, answer what the AI asks you to hear or decide, and
listen to takes and voices. It needs nothing more than the tool: the server is written with
Python's standard library, and the page is plain HTML, CSS and JavaScript that come with the
tool. The page loads nothing from the internet.

The plugin can use the page or ask in chat. See [setup](../../skills/reference/setup.md), section 4.

## Starting it

From the folder of a work (or with `--project`):

```
fullcast ui
```

The command prints the address of the page, such as `http://127.0.0.1:53817/#token=...`, and
opens it in your browser. `fullcast ui --no-open` prints the address without opening a
browser; `fullcast ui --port 8765` uses that port instead of a free one (a port already taken
is refused with a message that says so; on Linux and macOS, the port of a run just stopped can
stay refused for about a minute). Press Ctrl+C to stop the page: the productions started from
it keep running.

Run one `fullcast ui` per work: that is the supported use (open its address in as many browser
tabs as you like). Nothing stops a second server on the same work, but the two do not know of
each other: two remarks left at the same moment through both, or through a page and `fullcast
remarks at --note` or `fullcast remarks bookmarks`, can lose one (each writes
`review/remarks.jsonl` whole), the last draft or answer of a request written wins, and two
starts at the same moment are not kept from overlapping until one of them shows in the work's
status (a second or two).

## The page, and the address of a view

A column on the left lists the views; the one you look at fills the rest.

| In the column | What it is | Address |
|---|---|---|
| Home | what waits for you, the work under way, every volume | `#/` |
| Requests | what the AI asks you | `#/requests` |
| Guard | the GPU guard | `#/guard` |
| Journal | what happened | `#/journal` |
| Tracks | the work's music, the transitions to hear | `#/music` |
| Voices | every voice of the work, by character | `#/voices` |
| Voice bank | the voices kept from one work to the next | `#/voice-bank` |
| Media voices | the voices found in media items; only for a work with a `media/` folder | `#/media-voices` |
| a volume | its Summary, Takes, Voices and Music tabs | `#/volume/<vol>`, then `/takes`, `/voices` or `/music` |

A folder that holds [music only](../../skills/reference/music.md#music-without-a-book) has four views: Tracks, which
opens first, Requests, Guard and Journal. A job at work on the music, with its buttons, is then at
the top of the Journal.

A chapter or a voice that is open is in the address too: `#/volume/<vol>/takes/<CC>`,
`#/volume/<vol>/music/<CC>`, `#/volume/<vol>/voices/<id>` (an id drawn from the voice's name,
never the name). So a reload and the browser's Back button bring back what you were looking at.

Beside Requests and Tracks, the column counts what waits for your answer; beside Guard, a word
says where it stands (on, off, pausing, blind). Each volume has a dot (green: its book is made;
blue: at work; orange: to be completed; grey: nothing made here, or not known yet, as its name
under the pointer says) and its number of chapters. The volumes past `read_up_to` come under
*Past your reading*. A work of one book (`single_volume`, until it has a second volume) names no
volume anywhere: the entry is *The book*, without a heading. In a window under 1000 pixels wide, the column is behind a button of the
header; Escape, a click on the page or the choice of a view closes it.

The header holds the work's title, the volume of every player of the page (kept for the next
time), the theme and the connection. The theme button goes from your system's light or dark to
always light, then always dark, and is remembered. The strings are in English and in French,
chosen from your browser's language.

The page asks the server for news every two seconds while it is shown, pauses while it is
hidden, and says when the server no longer answers, or answers with an error. It asks only for
the view you look at; the others are brought up to date when you open them. Each part is shown
when its own answer comes; until then it says that it is loading. When only one view's data
cannot be read, that view says so above what it showed last, and the rest goes on. The title of
the view, and the head of an open folder, stay in sight while you scroll: a folder can be
closed from anywhere inside.

## Home

- **What waits for you:** the requests to answer, the voices to approve, the transitions to
  hear, each leading to its place; a production that ended early is added when there is one.
  Under them, the takes to listen to, which are optional.
- **Under way:** the volume at work, or the work common to all volumes, with its state, its
  progress and its buttons (see [Acting on a production](#acting-on-a-production)).
- **Volumes:** a line each, in order: chapters, length, a mark for each step from the text to
  the library, and its state. A click opens the volume.

What a volume is said to be comes from the production while it runs, then from **what exists on
the disk**, whatever made it, a run of `produce` or another tool. "Not started" is said only
when nothing exists. The takes planned are those of the plan `produce` recorded; without one,
or when an annotation, the lexicon, the cast or the retakes changed after it, the server plans
the volume again in the background, in memory, never while anything of the work is at work, nor
for a volume past `read_up_to`. Until that is done, what is missing is said to be checked; when
the volume can no longer be planned (a voice, a reference or an annotation to complete), its
takes are said not counted. A reference recording replaced under the same name is only seen by
the next run.

## A volume

Its head says its state, its chapters, its length and its takes, with the button of what can be
done now. It stays the same over the four tabs, whose counts say what they hold for you.

### Summary

- What went wrong, first: a run that ended early or was killed, a production state that cannot
  be read, a guard that does not see the GPU; while the volume is at work, its progress.
- **Figures:** the takes made out of those planned, those to listen to, the music, the
  book (its length, its size, when it was made). When a chapter was assembled or mixed
  again after the book was made, the book is said older than its chapters: running the
  production again rebuilds and copies it.
- **Steps:** the same marks as on Home, each with its count.
- **Library** (with `output_dir`): how the library's file stands beside this book, by size and
  date: none, this very book, an older one, or another more recent one. It is looked at in the
  background, at most every fifteen seconds; a drive that is absent or does not answer is said
  unreachable and delays nothing.
- **Last run**, folded: its steps with their times, the tries per take, the takes below the
  threshold, its working and waiting time, and the output of a run started from the page. After
  a retake, those figures are of that one take, and the page says so; `fullcast status` counts
  the volume's whole history.

During a generation, the page estimates the time left at the pace so far, once ten takes are
made; the stretches that hold a pause or a wait for the GPU are left out.

### Acting on a production

The head of the volume (and Home, for the volume at work) offers only what applies:

- **At work:** Pause and Stop; **paused:** Resume and Stop. They write the work's control file,
  read by the production between steps, chapters and takes (see [produce](../../skills/reference/produce.md)). The
  page shows what the production then reports, not the button pressed.
- **Stopped before the end:** Continue the production. **With a book:** Run the production
  again, which redoes only the steps whose inputs changed since. **Nothing made:** Start the
  production. Each runs `fullcast produce <vol>`, the whole chain, on its own and without a
  window: closing the page or stopping `fullcast ui` does not stop it. Its output goes to
  `build/jobs/` ([formats](../../skills/reference/formats.md), section 16). The foot of the Summary says from which
  step it would go on. When the book is made and the run could make takes again, or when the
  page does not know yet from which step it would go on, it asks you to confirm first.
- **Copy to the library**, when the book is up to date and only its copy is left: it shows only
  when the library has no book of the volume, an older one, or another more recent one; not
  when the library cannot be reached or none is set. It runs the same `fullcast produce <vol>`
  (with `--no-auto-retakes` when the audit's retakes are all that would come before the copy),
  and the server refuses it when anything but the copy would run: no take is made again and the
  GPU is not used. The confirmation always gives the file the book goes to; it also says that
  the book already there is kept in the library's `archive` folder, and warns when that book is
  more recent than the one being copied.
- **One volume of the work at a time.** The control file and the status are the work's, not a
  volume's: while a volume is at work, whatever started it, the page offers no start for
  another one, says which is at work and refuses such a start (and a retake or an audition of
  another volume). A [queue of several volumes](../../skills/reference/produce.md#several-volumes-in-a-row) is started
  from the command line; while one runs, the page shows the volume that wrote the status last,
  and Pause or Stop there acts on every volume in flight.
- **Work common to all volumes** (music analysis, voices, media), which the tool logs as
  `vol00`, is not a volume. Home shows it under way with its own Pause, Resume and Stop, and no
  start is offered meanwhile. The music step of a production does some of this work: Stop there
  stops the production.

A second start while a production of the volume runs is refused. A pause or a stop left in the
control file by a run that ended is cleared first; a pause left by a command whose run cannot be
told alive (one of another machine, or of an older version) is kept: the production then waits
paused, and Resume goes on. A stop left by such a command is cleared once its status is ten
minutes old. A refusal goes once the state it refused changes.

### Takes

The chapters are on the left, each with its length and how many takes it has to listen to; one
not assembled yet says why.

**Go to an instant of the book**, at the top, finds what you heard in the finished book: type the
time your player shows (`3:12:40`, `62:03`, `3723` seconds or `1h02m03`). Its chapter opens, and
the take is chosen and shown in it, as "Show in the chapter" does; it is not played until you
ask. A line under the chapter's title gives the instant in the chapter, and says when no take is
said then (a silence, or music alone: the nearest one is shown), when the book is older than its
chapters (the answer is that of the chapters as they are now), and that in an opening or an
ending with music the take is a guess. `fullcast remarks at <vol> <time>` answers the same in a
terminal ([formats](../../skills/reference/formats.md), section 14).

The chapter you open shows, on the right:

- **Three filters**, each with its count: *To listen to*, *Under the threshold*, *With a
  remark*. The first holds the places of the chapter the tool says deserve an ear: the extracts
  written at assembly (`build/relisten/`, [formats](../../skills/reference/formats.md) section 10: a speech tag cut
  from its line, a take kept under the threshold, a take changed since the last listening), the
  takes kept under the threshold, and the speech tags spoken alone (the audit's `to_listen`,
  section 11, and each take's own verdict). Each take appears once, with why, and plays in
  context: the extract written at assembly when there is one, otherwise the chapter from the
  end of the take before it to the start of the take after it, with one more second on both
  sides, as the extracts are cut. The first five are shown, each with its player; the others
  are added below them only when you ask ("Show the N others", then "Fold the N others"), and
  the first five keep playing meanwhile. When an extract is written again (a retake), the list
  says so above its places. A chapter assembled for the first time, or changed almost
  everywhere, is said to be heard whole. Each card gives, under its player, the book's own words
  of the take concerned (the first of the place whose words differ), cut around the first of
  them when they are long, then says in plain sentences what was heard instead of what (three
  differences of a take at most, the others counted; a take of two words or less, or shorter
  than a second, is said to be one the listening model often gets wrong), what the place is (a
  speech tag cut from its line or spoken alone, a take changed, one of the most suspect by
  sound) and what else the checks reported. The time and the voice are that take's own, and
  "Show in the chapter" selects it below. Nothing marks a place as heard: the tool keeps no
  such record. **Details**, folded, holds the measures of every take of the place, in chapter
  order, and stays open while the list is refreshed: why the place is here, then each take's
  score beside the threshold ("score 0.78 (threshold 0.9)"), its tries, each reason with the
  value measured, the words expected (the book's text, or the text sent to the engine when
  that is what Whisper came closest to; for a speech tag cut from its line, the tag) and the
  words Whisper heard (`build/takes/<key>.transcript.json`), aligned as the volume audit aligns
  them: words heard otherwise are underlined, words not heard struck through, words heard but
  not in the text dotted and in italics, and a word Whisper was unsure of is followed by "?" (a
  legend under them says it). None of it for a volume past your reading.
- **The chapter:** one player for the assembled chapter (`build/chapters/<vol>/<CC>.wav`,
  fetched in parts as you seek) and one cell per take in reading order; a wider gap marks a
  long silence before a take. The take playing is highlighted and kept in view, except while
  you scroll the cells yourself. A click on a cell plays that take alone and shows it: its
  text, voice, emotion, verdict in words, tries, the remarks left on it; "Play the chapter from
  here" plays on from its start. The arrows move from take to take. When the chapter is
  assembled again (after a retake), the page says so and the player loads the new file.
- **A remark** is written to `review/remarks.jsonl` (section 14) with the volume, the chapter,
  the segment the take starts with and the take itself (its part, for a line cut into several
  takes); the AI reads it with `fullcast remarks list`, which says when that take was made
  again since. A remark on a take made again since says so beside it, and so does one whose take
  was not certain when it was left at an instant of the finished book; remarks that fit no
  take of the chapter any more (its lines merged or split since) are listed under the chapter
  with the segment they named. The take chosen stays chosen when the chapter is assembled again: the
  same take, or the one that now reads its line; a draft remark follows it.
- **Make it again now** asks you to confirm on the page, then runs `fullcast produce <vol>
  --retake <CC>/<segment> --chapters <CC> --no-auto-retakes` as the page starts a production: it
  takes the GPU, makes that take again with other seeds, checks it and assembles its chapter
  again, with its extracts to listen to. The check only reports what it finds: no automatic
  retake is asked, now or by a later run of the production while that take is in place, so none
  can replace the take you asked for. The run also makes the other takes of that chapter that
  are not made yet, such as lines whose text, voice or settings changed since the chapter was
  assembled: the confirmation says how many, before anything starts (nothing when there are
  none). No other chapter is made, and the book is neither rebuilt nor copied to the library:
  the volume then says that the book is older than its chapters, and running the production
  again rebuilds and copies it. It pauses while another program uses the card only if the GPU
  guard is on (the confirmation says which). Asked by you, the new take replaces the one you
  hear whatever the audit finds: listen to it once made. Refused while another volume of the
  work is at work. Follow it in the volume's Summary, whose last run is then that one.

### Voices

The voices that read a line of the volume, a card each, those with the most lines first: its
state in words and its lines. A search field and filters (all, to approve, refused, to complete,
approved, approval optional; those with nothing are hidden) narrow them. A voice is refused (on
which date, with your remark: this wins over any other state), approved (on which date,
and whether in the shared part of `cast.json` or in the volume's block), to approve (and
whether the volume needs its approval: the narrator, main and narrating characters), changed
since its approval (which references), or cannot be approved yet and why. The list is one stop
of the Tab key; the arrow keys move from voice to voice, Enter or a click opens one beside it
(under the cards in a window under 1200 pixels wide). Characters whose lines have no voice are listed above, with their
lines in all.

- **An open voice** shows its references by key, each with a player, its transcript (the words
  of the recording, read from the `.txt` next to it), how many lines of the volume read with
  it, whether an audition made it heard as it is now, and what `fullcast cast check` says of it
  ([casting](../../skills/reference/casting.md), section 5: a reference never checked by `cast add`, changed since,
  its end, its length...); then what `cast check` says of the voice itself (an emotion with no
  reference and no fallback, an approval needed or written by hand...), the fallbacks written
  for it in `cast.json` with the lines they read, and its audition examples: for each key, the
  reference as the engine hears it and one line of the volume read with it
  (`build/audition/<vol>/`, as `fullcast audition` writes them and its `listen.txt` names
  them), and, after `fullcast audition --fallbacks`, one line of each key a fallback sends to
  that reference, labelled with the key whose lines it reads. An example is current only when
  the tool can tell it was made from the reference as it is now: the reference file of this
  volume's audition is the one the reference gives now, the audition on record for it was made
  for this volume and recorded the reference as it is now (its transcript too), and the example
  is not older than the reference's transcript or its LoRA's files. Any other says why and does
  not count as heard (the confirmation and the answer of Approve list it as not heard): made
  with an earlier recording; "cannot tell: listen again in a new audition" (a transcript or a
  LoRA written since, or the audition on record made for another volume); or no audition
  recorded the reference as it is now. A voice that the listing of the folder does not name (an
  audition of other voices wrote it since) is looked for under the folder of its name only when
  that folder cannot be another voice's (another voice with the same folder name, or the same
  followed by `-2`, `-3`...): otherwise it shows no example rather than another voice's sound.
  When a poll brings other sounds for the open voice, the notice says so until one of its
  sounds is played, and the confirmation of Approve repeats it. Only the open voice has
  players: a cast of sixty voices builds no other sound player, and opening another voice lets
  the first one's players go. Space plays or pauses the sound last played, digits play the
  first sounds of the open voice.
- **Approve**, confirmed on the page, is the act of `fullcast cast approve <voice>`: the same
  function writes `"approved": true` and its record (the date and a digest of every reference,
  transcript and LoRA) in `cast.json`, in the shared part, or in the volume's block when that
  block changes what the voice plays (as `fullcast cast approve
  --audition` does). The confirmation says first where the approval holds (this volume only,
  or every volume whose block does not change the voice) and which references have no current
  audition example in this volume (not heard here: never a reason to refuse). What is approved
  is what was played: the page sends what its players were loaded from (the voice's revision
  and its sounds); when a poll brings other sounds for the open voice (a reference or an
  audition written again), the page says that the voice changed since you opened it, drops a
  pending confirmation and loads the new sounds, and the server refuses an approval of anything
  but what it would play now. After writing, the page says which references were not heard in
  an audition as they are now and which other volumes' blocks need their own approval: a volume
  you have read by name, the others past `read_up_to` as a count only. Approval is not offered
  for a voice whose references cannot be heard: a recording or a transcript missing, a format
  the page cannot play, a recording outside the work's folder (a linked voice library: the page
  plays files of the work only), a LoRA folder without `lora_config.json`, or no reference at
  all.
- **Refuse** needs a remark and is confirmed on the page: the remark is appended to
  `review/remarks.jsonl` with the volume and the voice ([formats](../../skills/reference/formats.md), section 14), for
  the AI to read with `fullcast remarks list`. Nothing is written in `cast.json`: the voice is
  refused in this volume as long as such a remark is open, a minor voice too, and `fullcast cast
  check` reports it as an `approval` need, which stops `fullcast produce`. `fullcast remarks done
  <id>` closes the remark; so does approving the voice here, for all its open remarks in the
  volume.
- **A voice request** (see [Requests](#requests)) opens its voice here and says which open
  requests the decision answers. Approving or refusing a voice answers every open `voice`
  request about that voice and volume, with `"decision": "approved"` or `"refused"` (any sounds
  the request joined are marked skipped; a refusal's remark is kept on the first of them). With
  no request open, the decision is only the act itself.
- **Audition this voice**, and above the list **Audition every voice still to approve** (when
  there is one), run `fullcast audition <vol> --voices <name>` or `fullcast audition <vol>` as
  the page starts a production: detached, its output under `build/jobs/`. The confirmation says what
  it costs: it waits for the GPU and takes it (the lock and the queue of every GPU job), and whether it
  pauses for other programs, as the GPU guard stands. A second audition of the volume, or one
  while a production of the volume runs, is refused, and so is one while another volume of the
  work is at work. The page also refuses to start production or a retake during its audition of
  that volume. A voice whose name in `cast.json` the command line cannot be given (a leading
  dash, a comma) cannot be auditioned from the page, and one whose name is over 200 characters
  cannot be refused with a remark: the page says so. Examples appear in the tab as they are
  written, without a reload.

A reference made of parts (`fullcast cast add-many`, [casting](../../skills/reference/casting.md), section 6) shows
what `cast check` says of it like any other, its parts' findings included: a part too short or
with nothing heard, a part's text that does not match, a part with tight edges, a part that may
be another voice, and timbre only asked for a voice that has references with a transcript.

### Music

The volume's music (see [music](../../skills/reference/music.md)). A line of counts (chapters, those with music,
plans, mixed, the share of the volume under music), a filter (all, or with a warning or an
error), then a folder per chapter, closed when the volume has more than four chapters, its head
saying the state of the chapter's plan (no plan; written, with errors by `fullcast music
check`; checked, not mixed; mixed; mixed but out of date), the coverage of its mix and its
counts of warnings and errors. A chapter of `music/bookends.toml` is shown as the opening, the
quote or the ending, never as a chapter without a plan: its state is that of its part of the
bookends plan, in the same words, or what keeps it from being mixed (its track is not in the
library, the bookends plan is missing or out of date…); a quote is said by the voice alone. The
counts say how many of the chapters are bookends, and count none as a plan. While the volume is
loading, or when it could not be loaded, no other volume's chapters show.

Inside an open chapter: a frieze of its whole length, a coloured block per track where it plays
and a line per splice; a row per track (from when to when in the mix, its label under the
titles rule, its id in small, in one piece or by how many splices and which, those it starts
and stops by among them, a song or not, how it ends, whether its transitions are kept) with a
player for each of its splices, the splice marked on the bar and its time in the chapter beside
it; what `fullcast music check` says, in sentences; its extracts to hear again
(`build/music/relisten/<vol>/<CC>/`, each played on the page's one volume), each said in words
(the start of a track, a splice, its end, and when) with the name of its file in small. A mix
made from another plan than the present one gives no place: the tracks are listed without their
times, until the chapter is mixed again; extracts whose names are not those of the mix are
listed by their names alone. Last, a button, "Remix this chapter", that starts `fullcast music
render <vol> <CC>`; the button is refused while a production of the work runs, or while another
remix runs.

### A volume past your reading

A volume past `read_up_to` has a Summary only, in numbers and fixed words: its steps, its takes
and their length by chapter, its voices by state, its chapters mixed, its book. No title, name,
text, transcript, plan or sound; its remarks, retakes, approvals, refusals and auditions are
refused. You may still start, pause and stop it. Home shows its line in the same way.
Its voices are the AI's to prepare, out of your sight; the few you have to hear come as
anonymous requests (see Requests below).

## Requests

What the AI asks you to hear or decide (`fullcast request new`, see [formats](../../skills/reference/formats.md),
section 13). Beside the title, how many wait and how many are answered or closed. Those that
wait come first, oldest first, a folder each: its title (a transition request: its track), how
many of its items are answered ("to answer" or "ready to send" when it has only one), then its
kind, its volume and its sounds. The first that still waits opens by itself when the page first
shows them; a folder then stays as you leave it. Inside, what the AI asks in its own words:

- **Listening:** each item's sounds are players under neutral names (A, B, C...), the choice
  the item allows (one, several, or none: defects and a remark only), the defects you heard in
  each sound, a remark. In a **blind** listening the names say nothing: the order is drawn when
  the request is made and is the same on every page; what each sound was shows beside your
  answer once you submit.
- **Choice:** the facts the AI gives as a small table, the sounds to play when it has some,
  each under its label from the start (how each one spells the word, when the choice is of a
  spelling; two tracks to compare, say), the options side by side, "other" with your own text,
  a remark.
- **Voice:** a button opens the voice in its volume's Voices tab, where you approve or refuse
  it (that answers the request).
- **Transition** (music): one folder per track, its head always shown: the track's name (by the
  titles rule of [music.md](../../skills/reference/music.md), then its id in small) and how many of its transitions
  have an answer. Above them, when several tracks wait, how many tracks the
  open requests are about, and how many of their transitions have no answer yet. Each transition is one short block: a head line (its kind, its points, its
  length; its answer as a green or red mark), one player with a line across its slider at each
  splice, the splice times beside it (click one to play from two seconds before it), **keep**
  or **refuse**; folded under **Details**, the other facts, "not now" and a remark. The defects
  heard are offered only once you refuse, and are optional; a kept transition carries none.
  Outside a text field, `k` keeps and `r` refuses the transition whose item holds the focus (in
  this view and in Tracks), then the next one is brought into view (its folder opened).
- A kind this version cannot show (a transition request made by an older version) says so.

Any item can be skipped. Your answers are saved as a draft as you give them (a choice at once,
a text when you leave the field or within a few seconds): a reload, or another page on the same
request, finds them. **Submit** asks you to confirm on the page, then the request is read-only
and moves to the folder of the answered and closed ones, at the end. A bar at the bottom of the
view says how many answers are ready and in how many requests: **Send the finished answers**
sends, one after the other and without asking again, the requests whose every item is answered
or skipped. It says how many stay; the folder of a request that fails is opened, its error
inside.

The players fetch a sound only when you play it, and play one sound at a time on the whole
page. Shortcuts, listed under the requests, act only when you are not typing in a field: space
plays or pauses the last sound, the left and right arrows move 5 seconds back or forward, 1 to
9 play variant 1 to 9 of the item you are in.

A request about a volume past `read_up_to` is only counted, unless the AI marked it
`anonymous`; so is a request of no volume while `read_up_to` is set. `fullcast request new`
refuses to make such a request unless it is `anonymous`; one made before the boundary was
set or lowered stays counted here, and its owner answers it in chat.

`fullcast request wait` returns at once on such a request, telling the AI to ask you in chat.
The AI can wait for submission with `fullcast request wait <id>` or return when you tell
it you have answered. It reads `fullcast request show <id> --json` and applies your choices.
Skipping leaves the decision open. For a second round, ask for a new request.

What you type and have not sent yet (a remark on a take or a voice, the name of a group) is kept
in the page's memory: you can go to another view, chapter or volume and find it back, but a
reload loses it. The answers to a request are the exception: their draft is saved in the work.

## Guard

The machine's GPU guard (see [produce](../../skills/reference/produce.md)): its switch, for every work of this user,
and beside it where the GPU stands; the thresholds in force; what the guard sees now (which
programs use the GPU and how much, our engine apart); the GPU lock and the jobs waiting for it;
the history of the guard's pauses. While the switch was never set, two buttons, Turn on and
Turn off, take its place: a work whose `project.toml` has `[gpu] pause_for_games = true` is
guarded meanwhile. While a production of the work runs, the page shows that production's guard
state and, during a pause, the program behind it; otherwise, and only while this view is shown,
the server reads the GPU itself, once per interval at most, and not while another job holds the
GPU lock: it then says busy only after the readings in a row the rule asks for, as a run would,
and names a program over the thresholds in one reading as such. When the guard cannot see the
GPU, the view says why. The thresholds shown are those a run of this work applies: when its
`project.toml` still has an old `[gpu] games` list, the view names it, says that it pauses the
work while the guard is on, and how to remove it. When the machine's settings file cannot be
read, the view says that productions are guarded with the default rule until it is corrected,
and the switch cannot be moved; for a file that cannot be written, it says so when you try. A
program over the thresholds in one reading is said as seen and not confirmed yet, never as
"nothing else uses the GPU".

### Calibrating the guard

Compare `fullcast guard status` with `fullcast guard watch --seconds 120` during normal use
and again while playing. Check which process crosses the threshold and whether the reading
says busy. If a game goes unnoticed or another program triggers a pause, see the
[guard rules](../../skills/reference/produce.md) and [machine settings](../../skills/reference/formats.md), section 15, for thresholds,
`always_busy` and `ignore`. The switch affects all your projects.

## Journal

The course of each production: steps, the GPU taken and released, pauses and why, errors, the
end; a separation per day, a coloured mark for what went wrong. Like lines that follow each
other are folded into one, which a click opens: the steps skipped, the chapters mixed without a
warning, the tries of the takes ("96 takes kept; 142 tries refused: end cut off 61, ..."). An
error or a warning is never folded. The engine's sessions (opened, starting, ready, closed) are
left out; a hang or a crash of the engine is shown. **Show every line**, at the right of the
title, shows them all. Newest last; it keeps your place unless you are at its bottom. The lines
of work common to all volumes are marked as such. The page reads only the end of a long log: it
then says that earlier lines are not shown, and a stretch of tries that began before the first
line shown says that its counts are of the lines shown only.

## Tracks

The work's music (see [music](../../skills/reference/music.md)). *To listen* comes first: the open requests of kind
`transition`, one folder per track, each transition shown and answered as in the Requests view
(`k` keeps, `r` refuses the one in focus; the draft and the answer go through the same
requests, and a draft saved there is taken here, never written over); a button starts `fullcast
music record`, which files the answers sent into the register, and is refused while a
production of the work runs. *Library*: its counts (tracks, analyzed, in degraded mode, with a
sheet, described by the AI if some are, sung), a text filter (label or id) and quick filters (all,
to hear, analyzed, with kept transitions, each with how many), then one line per track: its label
(by the titles rule, its id in small beside it), its length, the state of its analysis, its
transitions kept, refused and to hear again, how many cues of the plans use it, and a button that
plays its canonical decoding; a track with transitions to hear has a button that opens its folder
above. A track whose sheet you did not hear says "described by the AI, not by you". On the light
path of [music](../../skills/reference/music.md#your-path-with-the-plugin), *To listen* and its two filters show only while
there is something in them, and the counts of degraded analyses and of sheets are left out. A
collection is a folder that directly holds track files under a `[[tracks]]` entry of
`music/music.toml`; a track is in one only, even when the same recording has files in several. When
there is more than one, the library has a folder per collection (closed until opened, opened where a
filter finds a track), in the order of the entries, then by name (`Disc 2` before `Disc 10`), then
the tracks under no entry. A collection is named by its path below the entry (`Box set / Disc 2`),
or by the entry's own folder name for the files directly in it, only when every one of its tracks
may show its title, else "Collection 1", "Collection 2"…

The library's routes are not by volume: their filter (`music_api.library_view`) keeps to a
convention. A track's line is built of numbers and fixed words, checked as such, plus two
values: its label, made by the titles rule, and the address of its decoding; a collection's
name is sent only under the same rule. No full path, file name, other folder name, sheet text
or plan reason is sent; read that filter as a convention when you change it.

## Voices of the work

Every voice of the work, to look at and to listen to. A folder per character of
`characters.json`: the narrator first, then the main characters (the one who tells the book
first), then the others by name. So a character read by one voice as a child and by another later
is one folder. Characters whose names differ only by one qualifier in brackets at the end
("Ilse", "Ilse (child)", "Ilse (older)") share a folder too, named by what they have in common; a
name with a qualifier that is alone of its kind, such as "Guard (north gate)", stays whole. In a
shared folder each voice comes once and says whom it reads and when ("Reads Ilse in volumes 1 to
3, and Ilse (child)."), and the folder counts as a main character's, or as that of the one who
tells the book, when one of them is. Its head stays in sight while you scroll and says how many
voices and references the character has, how many voices are approved, how many are refused, and
how many you have to listen to (those whose approval a volume waits for). A field looks for a folder, a character or a
voice by name.

In it, a folder per voice, in the order of the volumes it reads, with those volumes and its state
in its head (they open with their character when there are four or fewer). A folder that holds
one voice only has no folder in it: its head gives the volumes, the number of references and the
state of that voice, and it opens on the voice itself, with the voice's name when it is not the
folder's. An open voice says where its approval stands, in the words of a volume's [Voices
tab](#voices) (refused, with your remark, approved on which date, changed since, approved by hand without a record, cannot
be approved yet and why), whose recordings it borrows or whom it lends its own to, whether it has
a LoRA or is timbre only, and its fallbacks. Each reference has a player of its own and its
transcript. A voice of `characters.json` that `cast.json` does not hold yet says so. A last
folder holds the voices of `cast.json` that no character reads: lent to others, or unused.

Nothing is approved here: the link of a voice opens it in the Voices tab of the last volume read
where it speaks, where approving, refusing and auditions are, with what `fullcast cast check`
says of it. What the view shows is the voice as that volume plays it; when the block of another
volume in `cast.json` gives it other recordings or an approval of its own, a second link leads
to that volume. A voice refused in one volume you have read shows as refused wherever it plays the
same recordings, with a link to the volume of the refusal.

The view comes from `GET /api/voices`, which writes nothing. With `read_up_to` set, it names a
character only when the annotations of a volume you have read name them, and a voice only when it
reads such a character there or lends it its recordings (the rule of `fullcast cast show`). The
other voices of `cast.json`, of later volumes or of none, are one count, under no character, and
so are the characters of `characters.json` that no volume you have read names. Folders are shared
among the characters shown only: a variant you have not met changes no folder and no name. A
voice whose volumes reach `read_up_to` or go past it is said to read "from volume 7", never up to
where it stops: that it changes later would tell something.

## Voice bank

The machine's [voice bank](../voice-bank.md), the same in every work: a folder per entry, with its
label, its language, its number of references and their length. Open, it gives the description, the
emotions, where it comes from, the note on the rights, a warning when its language is not the
work's, and a player per reference with its transcript. A field looks for words in all of that but
the transcripts. Nothing is written here: an entry shows the `fullcast bank use` command to copy,
for the whole work or for one volume. Without a folder set, the view gives the command that sets it.

The view comes from `GET /api/bank`. An entry belongs to no volume, so `read_up_to` hides none: what
may be shown of a voice past it was settled when it was kept ([formats](../../skills/reference/formats.md),
section 17). The sounds are served as the others are, by an address with the session's key, from the
bank's `sounds/` alone. A voice of the work that reads the bank plays the same way in the Voices views,
under the boundary of its volume, and a note says where its recordings are.

## Media voices

The voices found in media ([media](../../skills/reference/media.md)), for a work with a `media/` folder.

They are not tied to a volume: by dub group, the media items prepared out of all, the lines of
`media/speakers.tsv` matched to a voice or not, the alerts, and the groups nobody named
(`fullcast scout groups`), each with its label, its voice and its marks, and a player for each
of its representative clips (one sound per clip, never joined). The boundary is judged media item
by media item: a group's clips, seconds and media items count its readable media items only, and only a
clip of a readable media item is ever given an address. A group heard only in media items past
`read_up_to`, and a hidden line, are only counted, with no player and no gesture. The voices
offered for a name are those `fullcast cast show` names. What waits in the hidden store is
never shown: while a line that became readable still waits there, the page shows the line by
its id, writes nothing, and asks to run `fullcast scout speakers`, which reveals it. A gesture
is written in `media/speakers.tsv` only if the table has not changed since the page read it.

The view has a folder per dub group, its head giving how many groups carry a decision and how
many are to listen to again, then its counts (media items prepared, with the `fullcast media
prepare` command to run while some are not, lines matched or not, alerts, and a count of what
is past `read_up_to`), and a folder per group. A group's head gives its label (or its voice; an
unnamed group says so) with its id in small, and where it stands. A group is the tool's guess,
which the view says. Opened, it has a player per representative clip, a field to name it (free
text, or a voice from the list of those `fullcast cast show` names), **Join them** (same voice
as another group of the dub), **Two voices mixed**, **Discard**, and **Still the same voice:
confirm** for a group to listen to again. Each gesture writes its column of the group's line in
`media/speakers.tsv`: `label` and `voice`, `same_as`, `split = yes`, `use = no`, or `recheck`
emptied; a free text stays a label until the AI ties it to a voice of `cast.json`. A name being
typed is kept while the page refreshes. A refusal is said under the group (the table changed
meanwhile: the page reads it again; look, then redo the gesture), and while a line waits to be
revealed no gesture is offered until `fullcast scout speakers` has run.

## Limits

The guard has been measured on a Windows desktop and with the engine running. A real game and
the Linux activity probe still need testing. A blind probe cannot detect load. Keep the server
running for new answers. Closing it leaves detached jobs running, and restarting it requires
the new address. A change of `project.toml` needs no restart: the page reads it again at the
next answer.

The server keeps what it read of the work's files, and what it worked out from them, and reads a
file again when its size or its times change. It keeps it in memory and, for the next launch, in
`build/cache/page_index.sqlite`: a cache, which you can delete at any time. Nothing else of the
work is written for that. Like the files it is made from, the index holds the text of every
volume, those you have not read included; the page shows no more of it than of the files.

The first time, it reads the volumes you have read, one after the other and starting with the
one you open, then the voices of the work: a few minutes for a work of two dozen volumes, during
which it stops for every request of the page. Until a volume's turn comes, its marks and counts
say that they are being checked, and a tab opened that early can take a few seconds. The rest of
the page shows meanwhile. The launches after that look for what changed, in a few seconds, and
work out that part alone. All of it is read again after an update of `fullcast` or when the
folder of the work moves, and the volumes are worked out again when `project.toml` changes.

## Security

The page can stop a production and write decisions: it must obey you alone, even on your own
computer.

- The server listens on `127.0.0.1` only: no other machine can reach it.
- Each run draws a new random key. It travels in the fragment of the address (the part after
  `#`), which a browser never sends over the network; the page keeps it for its tab only (never
  in a cookie) and sends it with every call. Another web page open in the same browser does not
  know it. Keep the printed address to yourself while the server runs.
- To open the page, the address with its key is handed to your browser: other programs run by
  the same user can see it there (on Linux, other users of the machine too, in the arguments of
  the browser started for it), and the browser's history keeps it. The key dies when the server
  stops: an address kept from an earlier run opens nothing.
- Every request must name the server itself (`127.0.0.1:<port>` or `localhost:<port>`), and a
  request sent by a page of another site is refused.
- The server plays only the sound files it listed itself, under random names that say nothing
  of the file. An address of a sound carries its own key, derived from the session's key but
  good for listening only. It names the file as it was listed: a file written again since (a
  chapter assembled again) gets a new address, and the old one is no longer served. A part of a
  sound is read whole and the file let go before it is sent; a whole sound is sent in such
  parts, each read through its own short opening (a `HEAD` reads no byte but opens the file for
  a moment too). On Windows a file open there cannot be replaced: the assembly of a chapter
  tries its replace again for about a second, so that the page playing a chapter does not keep
  fullcast from assembling it again. If the file changes while it is being sent, the server
  ends the connection rather than send the rest of another file.
- For a volume past `read_up_to` in `project.toml`, the page shows counts and fixed words
  (states, step names, refusal codes), never text or a name, and plays no sound (the same rule
  as `fullcast status`). The boundary is the one `project.toml` holds now, not at launch:
  setting or lowering `read_up_to` while the page is open applies to its next answer (the
  addresses of sounds of a volume now past it stop playing), with no restart; while
  `project.toml` cannot be read, every volume is treated as past the boundary; a voice's
  address in the page is a digest of its name, and the routes that act on a voice refuse such a
  volume before looking the voice up.
