# The local page

`fullcast ui` starts a small web server on your own computer and opens a page in your browser
where you follow a production, act on it, answer what the AI asks you to hear or decide, and
listen to takes and voices. It needs nothing more than the tool: the server is written with
Python's standard library, and the page is plain HTML, CSS and JavaScript that come with the
tool. The page loads nothing from the internet.

The plugin can use the page or ask in chat. See [setup](setup.md), section 4.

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
each other: two remarks left at the same moment through both can lose one (each server writes
`review/remarks.jsonl` whole), the last draft or answer of a request written wins, and two
starts at the same moment are not kept from overlapping until one of them shows in the work's
status (a second or two).

The page has five tabs: Follow-up, Requests, Takes, Voices and Guard. It asks the server for
news every two seconds while it is shown, pauses while it is hidden, and says when the server
no longer answers, or answers with an error. It asks only for the tab you look at: another tab
keeps what it showed last and is brought up to date as soon as you open it. Each part is
shown when its own answer comes, without waiting for the others; until its first answer, it
says that it is loading. The count on the
Requests tab stays right from any tab; those on Takes and Voices are the last ones read.
When only one tab's data cannot be read (a volume
the route refuses, an error on the server), that tab says so above what it showed last, and
the other tabs go on. Its strings are in English and in French, chosen from your browser's
language; light or dark follows your system's setting. The page's header (the work's title,
the volume, the connection and the tabs) stays in view as you scroll, and so does the head of
an open folder, its name and its count, until you scroll past its end: you can fold it from
anywhere inside.

## Follow-up

The page opens on this tab. Every volume of the work has a block, the one at work first. Its
state comes from the production while it runs (at work, waiting for the GPU, paused, paused by
the guard) or when its last run ended early; then from **what exists on the disk**, whatever
made it, a run of `produce` or another tool: the book, else the chapters mixed, else the
chapters assembled, else the takes made, each out of those planned. "Not started yet" is said
only when nothing exists. The takes planned are those of the plan `produce` recorded; without
one, or when an annotation, the lexicon, the cast or the retakes changed after it, the server
plans the volume again in the background, in memory, never while anything of the work is at
work, nor for a volume past `read_up_to`. Until that is done, the count of the recorded plan is
shown and the block says that missing takes are still to be checked; when the volume can no
longer be planned (a voice, a reference or an annotation to complete), the count is said
unknown. In both cases a book that exists is said made, but "Finished" is not said: it takes
the book, with every take planned made, every chapter assembled and every chapter that has
music mixed. A reference recording replaced under the same name is only seen by the next run.

The block also shows the step the volume is on, the takes made out of those to make in
this generation, the tries per take and the takes below the
threshold of the last run (after a retake, those of that one take: the block says so; `fullcast
status` counts the volume's whole history), its working and waiting time, an estimate of the
time left at the pace of the generation so far (once ten takes are made; working time only:
the stretches that hold a pause, a pause of the GPU guard or a wait for the GPU lock are left
out), and the number of takes kept below the threshold, with a button that opens them in the
Takes tab. A volume `produce` ran on shows its steps with their times. A volume with a book
says where it is; when a chapter was assembled or mixed again after the book was made (a retake
from the Takes tab), it says that the book is older than its chapters: running the production
again rebuilds it and copies it. With a library (`output_dir`), it says how the library's file
stands beside that book, by size and date: none, this very book, an older one, or another more
recent one. The library is looked at in the background, at most every fifteen seconds; a drive
that is absent or does not answer is said unreachable and delays nothing.

A volume past `read_up_to` shows its name only, unless it is at work or had news in the last
three days: it then has its block, in numbers.

Each block offers only the actions that apply to the state the production reports:

- **At work:** Pause and Stop; **paused:** Resume and Stop. They write the work's control file,
  read by the production between steps, chapters and takes (see [produce](produce.md)). The
  block shows what the production then reports, not the button pressed: a pause shows once
  the production has paused.
- **Stopped before the end:** Continue the production, which picks up where it stopped (the
  steps done and the takes made are kept). **With a book:** Run the production again, which
  redoes only the steps whose inputs changed since. **Nothing made:** Start the production. A
  volume made by another tool is offered to continue or to run again too, and the line below
  says that the chain never ran on it here: its takes are kept, the other steps are done again.
  Each runs
  `fullcast produce <vol>`, the whole chain, as you would type it, on its own and without a
  window: closing the page or stopping `fullcast ui` does not stop it. Its output goes to
  `build/jobs/` ([formats](formats.md), section 16). A second start while a production of the
  volume runs is refused, with the volume lock's message when that lock is what refuses it. A
  pause or a stop left in the control file by a run that ended is cleared first; a pause left
  by a command whose run cannot be told alive (one of another machine, or of an older
  version) is kept: the production then waits paused, and Resume goes on. A stop left by such
  a command is cleared once its status is ten minutes old, as for a run that ended. A refusal shown
  under a block goes once the state it refused changes.
- While a generation runs, its progress; once finished, the volume's totals and where its book
  is.
- **One volume of the work at a time.** The control file (pause, stop) and the status are the
  work's, not a volume's: while a volume is at work (a production, a retake, an audition,
  started from the page or from a terminal), the page offers no start for another one, says
  which volume is at work and why, and refuses such a start (and a retake or an audition of
  another volume) with that sentence. A volume that shows its name only can be started from the
  section under the blocks once nothing is at work. From the page it is still one volume at a time: a
  [queue of several volumes](produce.md#several-volumes-in-a-row) is started from the command
  line, and while one runs, the page shows the volume that wrote the status last, and Stop or
  Pause there acts on every volume in flight.
- **Work common to all volumes** (music analysis, voices, media), which the tool logs as `vol00`,
  is not a volume: no list of the page shows it. Its lines stay in the journal, marked as common
  to the whole work; while it runs the page says so under the blocks and offers no start. Pause,
  Resume and Stop stand beside that sentence: the control file is the work's, so they act on
  the job as on a production. The music step of a production does some of this work: the
  volume's own buttons then give way to these, and Stop there stops the production.
- **The journal** tells the course of each production (steps, the GPU taken and released,
  pauses and why, errors, the end), the tries of the takes folded into one line per stretch
  ("96 takes kept; 142 tries refused: end cut off 61, ..."). The engine's sessions (opened,
  starting, ready, closed) are left out; a hang or a crash of the engine is shown. A box shows
  every line. Newest last; it keeps your place unless you are at its bottom. The page reads only the end of a long
  log: it then says that earlier lines are not shown, and a stretch of tries that began before
  the first line shown says that its counts are of the lines shown only.

For a volume past `read_up_to`, the block holds numbers and fixed words only; you may still
start, pause and stop it.

## Requests

What the AI asks you to hear or decide (`fullcast request new`, see [formats](formats.md),
section 13). The tab's count is the number of requests waiting for your answer. Open requests
come first, oldest first, each a folder: its head gives its title (a transition request: its
track) and how many of its items have an answer. The folders start closed; the first that still
waits opens by itself when the page first shows them, and a folder stays open or closed as the
page updates. Inside, what the AI asks in its own words:

- **Listening:** each item's sounds are players under neutral names (A, B, C...), the choice the
  item allows (one, several, or none: defects and a remark only), the defects you heard in each
  sound, a remark. In a **blind** listening the names say nothing: the order is drawn when the
  request is made and is the same on every page; what each sound was shows beside your answer
  once you submit.
- **Choice:** the facts the AI gives as a small table, the sounds to play when it has some,
  each under its label from the start (two tracks to compare, say), the options side by side,
  "other" with your own text, a remark.
- **Voice:** a button opens the voice in the Voices tab, where you approve or refuse it (that
  answers the request; the Requests tab takes no decision for it).
- **Transition** (music): one folder per track, its head always shown: the track's name (by
  the titles rule of [music.md](music.md), then its id in small) and how many of its
  transitions have an answer. Above them, when several tracks wait, how many tracks and transitions are left to hear.
  Each transition is one short block: a head line (its kind, its points, its length; its
  answer as a green or red mark), one player with a line across its slider at each splice,
  the splice times beside it (click one to play from two seconds before it), **keep** or
  **refuse**; folded under **Details**, the other facts, "not now" and a remark. The defects heard are offered only once you refuse, and are optional; a kept
  transition carries none. Outside a text field, `k` keeps and `r` refuses the transition
  whose item holds the focus (in this tab only), then the next one is brought into view (its
  folder opened).
- A kind this version cannot show (a transition request made by an older version) says so.

Any item can be skipped. Your answers are saved as a draft as you give them (a choice at once,
a text when you leave the field or within a few seconds): a reload, or another page on the same
request, finds them. **Submit** asks you to confirm on the page, then the request is read-only
and moves to the folded list of answered and closed requests below. Under the open requests,
**Send all the answers (N)** sends, one after the other and without asking again, the N answered
requests: nothing waits in their folder and their own button would send them now. The line beside
it says how many stay; the folder of a request that fails is opened, its error inside.

The players fetch a sound only when you play it, and play one sound at a time on the whole
page. The volume slider in the page's header sets the volume of every player in every tab,
a sound playing included, and is kept for the next time the page opens. Shortcuts, listed on the tab, act only when you are not typing in a field: space plays or
pauses the last sound, the left and right arrows move 5 seconds back or forward, 1 to 9 play
variant 1 to 9 of the item you are in.

A request about a volume past `read_up_to` is only counted, unless the AI marked it
`anonymous`; so is a request of no volume while `read_up_to` is set. `fullcast request new`
refuses to make such a request unless it is `anonymous`; one made before the boundary was
set or lowered stays counted here, and its owner answers it in chat.

`fullcast request wait` returns at once on such a request, telling the AI to ask you in chat.
The AI can wait for submission with `fullcast request wait <id>` or return when you tell
it you have answered. It reads `fullcast request show <id> --json` and applies your choices.
Skipping leaves the decision open. For a second round, ask for a new request.

## Takes

A volume and one of its chapters, chosen at the top (a chapter not assembled yet, or whose
audio and timeline do not match, says so). Until you choose one, the tab opens on the first
volume you have read that has something to listen to, else on the last one with an assembled
chapter, else on the last one.

- **To listen to:** the places the tool says deserve an ear, in one list: the extracts written
  at assembly (`build/relisten/`, [formats](formats.md) section 10: a speech tag cut from its
  line, a take kept under the threshold, a take changed since the last listening), the takes
  kept under the threshold, and the speech tags spoken alone (the audit's `to_listen`,
  section 11, and each take's own verdict). Each take appears once, with why, and plays in
  context: the extract written at assembly when there is one, otherwise the chapter from the
  end of the take before it to the start of the take after it, with one more second on both
  sides, as the extracts are cut. The first five are shown, each with its player; the others
  are added below them only when you ask ("Show the N others", then "Fold the N others"), and
  the first five keep playing meanwhile. When an extract is written again (a retake), the list
  says so above its places. "Show in the chapter" selects the take below; the time given is
  that take's own start. Nothing marks a place as heard: the tool keeps no such record.
  Under each player, without a click, every take of the place, in chapter order, says why:
  its score beside the threshold ("0.78 / 0.9"), its tries, each reason in words with the
  value measured, then the words expected (the book's text, or the text sent to the engine
  when that is what Whisper came closest to; for a speech tag cut from its line, the tag) and
  the words Whisper heard (`build/takes/<key>.transcript.json`), aligned as the volume audit
  aligns them: words heard otherwise are underlined, words not heard struck through, words
  heard but not in the text dotted and in italics, and a word Whisper was unsure of is
  followed by "?" (a legend at the head of the list says it once). None of it for a volume past your reading.
- **The chapter:** one player for the assembled chapter (`build/chapters/<vol>/<CC>.wav`,
  fetched in parts as you seek) and one cell per take in reading order; a wider gap marks a
  long silence before a take. The take playing is highlighted and kept in view, except while
  you scroll the cells yourself. A click on a cell plays that take alone and shows it: its
  text, voice, emotion, verdict in words, tries, the remarks left on it; "Play the chapter
  from here" plays on from its start. The arrows move from take to take. When the chapter is
  assembled again (after a retake), the page says so and the player loads the new file.
- **A remark** is written to `review/remarks.jsonl` (section 14) with the volume, the chapter,
  the segment the take starts with and the take itself (its part, for a line cut into several
  takes); the AI reads it with `fullcast remarks list`, which says when that take was made
  again since. A remark on a take made again since says so beside it; remarks that fit no take
  of the chapter any more (its lines merged or split since) are listed under the chapter with
  the segment they named. The take chosen stays chosen when the chapter is assembled again:
  the same take, or the one that now reads its line; a draft remark follows it.
- **Make it again now** asks you to confirm on the page, then runs `fullcast produce <vol>
  --retake <CC>/<segment> --chapters <CC> --no-auto-retakes` as the Follow-up tab starts a
  production: it takes the GPU, makes that take again with other seeds, checks it and
  assembles its chapter again, with its extracts to listen to. The check only reports what it
  finds: no automatic retake is asked, now or by a later run of the production while that
  take is in place, so none can replace the take you asked for. The run
  also makes the other takes of that chapter that are not made yet, such as lines whose text,
  voice or settings changed since the chapter was assembled: the confirmation says how many,
  before anything starts (nothing when there are none). No other chapter is made, and the book
  is neither rebuilt nor copied to the library: the Follow-up block then says that the book is
  older than its chapters, and running the production again there rebuilds and copies it. It
  pauses while another program uses the card only if the GPU guard is on (the confirmation
  says which). Asked by you, the new take replaces the one you hear whatever the audit finds:
  listen to it once made. Refused while another volume of the work is at work. Follow it in the
  Follow-up tab, whose figures are then those of that run.

For a volume past `read_up_to`, the tab shows its chapters as counts only (takes, length, takes
to listen to): no text, no voice, no sound; remarks and retakes are refused there.

## Voices

A volume, chosen at the top, and the voices that read a line of it, in the order of `cast.json`,
each with its state in words: approved (on which date, and whether in the shared part or in the
volume's block), to approve (and whether the volume needs its approval: the narrator, main and
narrating characters), changed since its approval (which references), or cannot be approved yet
and why. The list is one stop of the Tab key; the arrow keys move from voice to voice, Enter or
a click opens one. Characters whose lines have no voice in the volume are listed above it,
one row each with their lines in all.

- **An open voice** shows its references by key, each with a player, its transcript (the words of
  the recording, read from the `.txt` next to it), how many lines of the volume read with it,
  whether an audition made it heard as it is now, and what `fullcast cast check` says of it
  ([casting](casting.md), section 5: a reference never checked by `cast add`, changed since, its
  end, its length...); then what `cast check` says of the voice itself (an emotion with no
  reference and no fallback, an approval needed or written by hand...), the fallbacks written
  for it in `cast.json` with the lines they read, and its audition examples: for each key, the
  reference as the engine hears it and one line of the volume read with it
  (`build/audition/<vol>/`, as `fullcast audition` writes them and its `listen.txt` names
  them), and, after `fullcast audition --fallbacks`, one line of each key a fallback sends to
  that reference, labelled with the key whose lines it reads. An example is current only when
  the tool can tell it was made from the reference as it is now: the reference file of this
  volume's audition is the one the reference gives now, the audition on record for it was
  made for this volume and recorded the reference as it is now (its transcript too), and the
  example is not older than the reference's transcript or its LoRA's files. Any other says
  why and does not count as heard (the confirmation and the answer of Approve list it as not
  heard): made with an earlier recording; "cannot tell: listen again in a new audition" (a
  transcript or a LoRA written since, or the audition on record made for another volume); or
  no audition recorded the reference as it is now. A voice that the listing of the folder does
  not name (an audition of other voices wrote it since) is looked for under the folder of its
  name only when that folder cannot be another voice's (another voice with the same folder
  name, or the same followed by `-2`, `-3`...): otherwise it shows no example rather than
  another voice's sound. When a poll brings other sounds for the open voice, the notice says so
  until one of its sounds is played, and the confirmation of Approve repeats it. Only
  the open voice has players: a cast of sixty voices builds no
  other sound player, and opening another voice lets the first one's players go. Space plays or
  pauses the sound last played, digits play the first sounds of the open voice.
- **Approve**, confirmed on the page, is the act of `fullcast cast approve <voice>`: the same
  function writes `"approved": true` and its record (the date and a digest of every reference,
  transcript and LoRA) in `cast.json`, in the shared part, or in the volume's block when that
  block changes what the voice plays (lot 1's own rule, the one `fullcast cast approve
  --audition` applies). The confirmation says first where the approval holds (this volume
  only, or every volume whose block does not change the voice) and which references have no
  current audition example in this volume (not heard here: never a reason to refuse). What is
  approved is what was played: the page sends what its players were loaded from (the voice's
  revision and its sounds); when a poll brings other sounds for the open voice (a reference or
  an audition written again), the page says that the voice changed since you opened it, drops
  a pending confirmation and loads the new sounds, and the server refuses an approval of
  anything but what it would play now. After writing, the page says which references were not
  heard in an audition as they are now and which other volumes' blocks need their own
  approval: a volume you have read by name, the others past `read_up_to` as a count only.
  Approval is not offered for a voice whose references cannot be heard: a recording or a
  transcript missing, a format the page cannot play, a recording outside the work's folder (a
  linked voice library: the page plays files of the work only), a LoRA folder without
  `lora_config.json`, or no reference at all.
- **Refuse** needs a remark and is confirmed on the page: the remark is appended to
  `review/remarks.jsonl` with the volume and the voice ([formats](formats.md), section 14), for
  the AI to read with `fullcast remarks list`. It approves nothing and withdraws nothing.
- **A voice request** (Requests tab) opens its voice here and says which open requests the
  decision answers. Approving or refusing a voice answers every open `voice` request about that
  voice and volume, with `"decision": "approved"` or `"refused"` (any sounds the request joined
  are marked skipped; a refusal's remark is kept on the first of them). With no request open,
  the decision is only the act itself.
- **Audition this voice**, and above the list **Audition every voice still to approve**, run
  `fullcast audition <vol> --voices <name>` or `fullcast audition <vol>` as the Follow-up tab
  starts a production: detached, its output under `build/jobs/`. The confirmation says what it
  costs: it waits for the GPU and takes it (lot 1's own lock and queue), and whether it pauses
  for other programs, as the GPU guard stands. A second audition of the volume, or one while a
  production of the volume runs, is refused, and so is one while another volume of the work is
  at work (one volume at a time, see Follow-up). The page also refuses to start production or
  a retake during its audition of that volume. A voice whose name in `cast.json` the command
  line cannot be given (a leading dash, a comma) cannot be auditioned from the page, and one
  whose name is over 200 characters cannot be refused with a remark: the page says so. Examples appear in the tab as they are written,
  without a reload.

A reference made of parts (`fullcast cast add-many`, [casting](casting.md), section 6) shows
what `cast check` says of it like any other, its parts' findings included: a part too short or
with nothing heard, a part's text that does not match, a part with tight edges, a part that may
be another voice, and timbre only asked for a voice that has references with a transcript.

The voices found in media ([media](media.md)) are served by their own routes, not tied to a
volume: by dub group, the episodes prepared out of all, the lines of `media/speakers.tsv`
matched to a voice or not, the alerts, and the groups nobody named (`fullcast scout groups`),
each with its label, its voice and its marks, and a player for each of its representative clips
(one sound per clip, never joined). The boundary is judged episode by episode: a group's clips,
seconds and episodes count its readable episodes only, and only a clip of a readable episode is
ever given an address. A group heard only in episodes past `read_up_to`, and a hidden line, are
only counted, with no player and no gesture. The voices offered for a name are those
`fullcast cast show` names. What waits in the hidden store is never shown: while a line that
became readable still waits there, the page shows the line by its id, writes nothing, and asks
to run `fullcast scout speakers`, which reveals it. A gesture is written in
`media/speakers.tsv` only if the table has not changed since the page read it.

Below the voices, the section *Voices found in media* shows them: a folder per dub group, its
head giving how many groups carry a decision and how many are to listen to again, then its
counts (episodes prepared, lines matched or not, alerts, and a count of what is past
`read_up_to`), and a folder per group. A group's head gives its label (or its voice; an unnamed
group says so) with its id in small, and where it stands. A group is the tool's guess, which
the section says. Opened, it has a player per representative clip, a field to name it (free
text, or a voice from the list of those `fullcast cast show` names), **Join them** (same voice
as another group of the dub), **Two voices mixed**, **Discard**, and **Still the same voice:
confirm** for a group to listen to again. Each gesture writes its column of the group's line in
`media/speakers.tsv`: `label` and `voice`, `same_as`, `split = yes`, `use = no`, or `recheck`
emptied; a free text stays a label until the AI ties it to a voice of `cast.json`. A name being
typed is kept while the page refreshes. A refusal is said under the group (the table changed
meanwhile: the page reads it again; look, then redo the gesture), and while a line waits to be
revealed no gesture is offered until `fullcast scout speakers` has run. With no `media/`
folder, the section does not appear.

For a volume past `read_up_to`, the tab counts its voices by state: no name, no transcript, no
sound; approving, refusing and auditioning are refused there.

## Music

The work's music (see [music](music.md)), in two views: *Tracks* for the whole work, and the
*Music* tab of each volume. In Tracks, *To listen* comes first: the open
requests of kind `transition`, one folder per track, each transition shown and answered as in
the Requests tab (`k` keeps, `r` refuses the one in focus; the draft and the answer go through
the same requests, and a draft saved in the Requests tab is taken here as that tab takes one,
never written over); a button starts `fullcast music record`, which files the answers sent into
the register, and is refused while a production of the work runs. *Library*: its counts
(tracks, analyzed, in degraded mode, with a sheet, sung), a text filter (label or id) and quick
filters (all, to hear, analyzed, with kept transitions, each with how many), then one line per track: its label (by
the titles rule, its id in small beside it), its length, the state of its analysis, its
transitions kept, refused and to hear again, how many cues of the plans use it, and a button
that plays its canonical decoding; a track with transitions to hear has a button that opens its
folder above. A collection is a folder that directly holds track files under a `[[tracks]]`
entry of `music/music.toml`; a track is in one only, even when the same recording has files in
several. When there is more than one, the library has a folder per collection (closed until
opened, opened where a filter finds a track), in the order of the entries, then by name (`Disc 2`
before `Disc 10`), then the tracks under no entry. A collection is named by its path below the
entry (`Box set / Disc 2`), or by the entry's own folder name for the files directly in it, only
when every one of its tracks may show its title, else "Collection 1", "Collection 2"…

The *Music* tab of a volume has a line of counts (chapters, those with music, plans, mixed, the
share of the volume under music), a filter (all, or with a warning or an error), then a folder
per chapter, closed when the volume has more than four chapters, its head
saying the state of the chapter's plan (no plan; written, with errors by `fullcast music
check`; checked, not mixed; mixed; mixed but out of date), the coverage of its mix and its
counts of warnings and errors. A chapter of `music/bookends.toml` is shown as the opening, the
quote or the ending, never as a chapter without a plan: its state is that of its part of the
bookends plan, in the same words, or what keeps it from being mixed (its track is not in the
library, the bookends plan is missing or out of date…); a quote is said by the voice alone. The
counts say how many of the chapters are bookends, and count none as a plan. While
the volume is loading, or when it could not be loaded, no other volume's chapters show.
The address names the last chapter opened (`#/volume/<vol>/music/<CC>`).

Inside an open chapter: a frieze of its whole length, a coloured block per track where it plays
and a line per splice; a row per track (from when to when in the mix, its label under the
titles rule, its id in small, in one piece or by which transitions, a song or not, how it ends,
whether its transitions are kept) with a player for each of its splices, the splice marked on
the bar and its time in the chapter beside it; what `fullcast music check` says, in sentences;
its extracts to hear again (`build/music/relisten/<vol>/<CC>/`, each played on the page's one
volume), each said in words (the start of a track, a splice, its end, and when) with the name of
its file in small. A mix made from another plan than the present one gives no place: the tracks
are listed without their times, until the chapter is mixed again; extracts whose names are not
those of the mix are listed by their names alone. Last, a button, "Remix this chapter", that
starts `fullcast music render <vol> <CC>`; the button is refused while a production of the work
runs, or while another remix runs. A volume past the owner's
reading shows counts only: chapters, bookends among them, plans, mixes and mixes up to date; never a cue, a plan's
reason or notes, or an extract.

The library's routes are not by volume: their filter (`music_api.library_view`) keeps to a
convention. A track's line is built of numbers and fixed words, checked as such, plus two
values: its label, made by the titles rule, and the address of its decoding; a collection's
name is sent only under the same rule. No full path, file name,
other folder name, sheet text or plan reason is sent; read that filter as a convention when you
change it.

## Guard

The machine's GPU guard (see [produce](produce.md)): its switch for every work of this user
(on, off, or never set, in which case a work whose `project.toml` has `[gpu] pause_for_games =
true` is still guarded), what it sees now (which programs use the GPU and how much, our
engine apart), the thresholds in force, the GPU lock and the jobs waiting for it, and the
history of the guard's pauses. While a production of the work runs, the page shows that
production's guard state and, during a pause, the program behind it; otherwise, and only
while this tab is shown, the server reads the GPU itself, once per interval at most, and not
while another job holds the GPU lock: it then says busy only after the readings in a row the
rule asks for, as a run would, and names a program over the thresholds in one reading as
such. When the guard cannot see the GPU, the tab says why. The thresholds shown are those a
run of this work applies: when its `project.toml` still has an old `[gpu] games` list, the
tab names it, says that it pauses the work while the guard is on, and how to remove it. When
the machine's settings file cannot be read, the tab says that productions are guarded with
the default rule until it is corrected, and the switch refuses to write over it (or, for a
file that cannot be written, says so). A program over the thresholds in one reading is said as
seen and not confirmed yet, never as "nothing else uses the GPU".

### Calibrating the guard

Compare `fullcast guard status` with `fullcast guard watch --seconds 120` during normal use
and again while playing. Check which process crosses the threshold and whether the reading
says busy. If a game goes unnoticed or another program triggers a pause, see the
[guard rules](produce.md) and [machine settings](formats.md), section 15, for thresholds,
`always_busy` and `ignore`. The switch affects all your projects.

## Limits

The guard has been measured on a Windows desktop and with the engine running. A real game
and the Linux activity probe still need testing. A blind probe cannot detect load. Keep the server running for new answers.
Closing it leaves detached jobs running, and restarting it requires the new address. A change
of `project.toml` needs no restart: the page reads it again at the next answer.

The server keeps in memory what it read of the work's files and reads a file again when its
size or its times change; it writes nothing in the work for that. For about a minute after it
starts, it also reads the volumes you have read, one after the other and starting with the one
you open, so that their Voices and Takes tabs show at once; it stops for every request of the
page. A tab opened before its volume's turn can take one to three seconds, longer when the
disk has not read these files since the computer started; the rest of the page shows
meanwhile.

## Security

The page can stop a production and write decisions: it must obey you alone, even on your own
computer.

- The server listens on `127.0.0.1` only: no other machine can reach it.
- Each run draws a new random key. It travels in the fragment of the address (the part after
  `#`), which a browser never sends over the network; the page keeps it for its tab only
  (never in a cookie) and sends it with every call. Another web page open in the same browser
  does not know it. Keep the printed address to yourself while the server runs.
- To open the page, the address with its key is handed to your browser: other programs run
  by the same user can see it there (on Linux, other users of the machine too, in the
  arguments of the browser started for it), and the browser's history keeps it. The key dies when
  the server stops: an address kept from an earlier run opens nothing.
- Every request must name the server itself (`127.0.0.1:<port>` or `localhost:<port>`), and a
  request sent by a page of another site is refused.
- The server plays only the sound files it listed itself, under random names that say nothing
  of the file. An address of a sound carries its own key, derived from the session's key but
  good for listening only. It names the file as it was listed: a file written again since (a
  chapter assembled again) gets a new address, and the old one is no longer served. A part of
  a sound is read whole and the file let go before it is sent; a whole sound is sent in such
  parts, each read through its own short opening (a `HEAD` reads no byte but opens the file
  for a moment too). On Windows a file open there cannot be replaced: the assembly of a
  chapter tries its replace again for about a second, so that the page playing a chapter does
  not keep fullcast from assembling it again. If the file changes while it is being sent, the
  server ends the connection rather than send the rest of another file.
- For a volume past `read_up_to` in `project.toml`, the page shows counts and fixed words
  (states, step names, refusal codes), never text or a name, and plays no sound (the same
  rule as `fullcast status`). The boundary is the one `project.toml` holds now, not at launch:
  setting or lowering `read_up_to` while the page is open applies to its next answer (the
  addresses of sounds of a volume now past it stop playing), with no restart; while
  `project.toml` cannot be read, every volume is treated as past the boundary; a voice's address in the page is a digest of its name, and the
  routes that act on a voice refuse such a volume before looking the voice up.
