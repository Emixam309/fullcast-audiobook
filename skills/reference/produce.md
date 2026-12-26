# `fullcast produce`: a volume from its annotations to its m4b

```
fullcast produce vol03 [vol04 ...] [--chapters 1,2] [--voices A,B] [--retake 07/0042] [--no-auto-retakes]
                       [--no-music] [--until STEP] [--dry-run] [--project FOLDER]
```

One command takes a volume whose annotations are written and whose voices are cast and
approved, and makes its audiobook. Every step is a command you can also run alone; `produce`
chains them, skips what is already done, and can be stopped and run again at any time.
It takes [several volumes in a row](#several-volumes-in-a-row) too.

## Steps

| Step | Does | Same as |
|---|---|---|
| `check` | every check of the whole volume: annotations, lexicon, voices. A main voice not approved after listening is an error here; any error stops the chain | `fullcast check vol03` |
| `plan` | the takes of every chapter | `fullcast plan vol03` |
| `generate` | the takes not made yet | `fullcast generate vol03` |
| `audit` | words said wrong, from the transcripts stored with the takes | `fullcast audit vol03` |
| `retakes` | one retake pass: a new take of each line the audit found wrong, then the audit again, reported only | `fullcast audit vol03 --retake`, then `generate` |
| `assemble` | each chapter from its takes, on this computer | `fullcast assemble vol03 --no-relisten` |
| `relisten` | the short extracts to listen to again, per chapter: around each speech tag (`tag`, whether cut from behind its line or said alone), each take kept below the threshold (`below_threshold`) and each change since the last extracts (`changed`), neighbours merged ([formats](formats.md), section 10) | `fullcast assemble vol03` |
| `music` | the mixes of the chapters that have a music plan with cues ([music](music.md)); without a `music/` folder or such a plan, one line and nothing done | `fullcast music render vol03` |
| `m4b` | the chapters as one m4b with chapters, tags and cover ([formats](formats.md), section 12): mono, the voice alone (the `voice` mode) when no chapter has a music plan, or with `--no-music`; else stereo, each chapter with a plan by its mix (the `mix` mode, [music](music.md#the-book)). A chapter with a plan whose mix is not up to date refuses the book: run the music step again, or produce with `--no-music`; it never falls back on the voice. With bookends, the book's order is opening, quote, text, ending in the `mix` mode; the `voice` mode leaves the three bookends out ([music](music.md#the-book-with-its-bookends)) | none |
| `copy` | the m4b copied to `[project] output_dir`, if set (`output_name` sets the path under it) | none |

**The GPU.** The worker (a container, or a process with the Windows engine) starts with the first take to make. When the generation
ends, its engines and the GPU lock are kept through the audit, which reads stored transcripts
in seconds, so that a retake pass starts at once instead of starting its engine and the check
models again (about a minute). Another GPU job waits those seconds longer. The GPU is released
as soon as the audit asks for no retake, after the retake pass, at a pause or on an error; the
container stops before the assembly. The m4b is encoded by a worker of its own, which never
takes the GPU: another GPU job may run meanwhile. A pause asked between two steps waits with
the GPU released.

**Speech tags.** A short tag after a line (`said Ilse`) is generated behind the end of that
line, then cut out in the real pause between them; a take that does not cut clean goes to the
next seed, and a line that never cuts clean gets its tag said alone, listed by the audit as a
tag to listen to. In the chapter, a tag keeps the level of the narration around it. See
[checks](checks.md), "After generation: speech tags". An upgrade that changes how tags are cut
makes every tag of the volume again at the next run, and no other take; each chapter holding
a tag is then assembled again. (The upgrade that brought this cut also sends a line ending on
a semicolon or a colon with a full stop in its place, not after it: those takes, tags or not,
are made again once too.) A line whose generation fails before any of its takes gave a clean
tag is not kept; the next run makes it again.

**One retake pass per line.** The retake pass asks each line once. The lines it asked are
noted before anything is made, in a `--chapters` or `--voices` run too, so a run stopped in
the middle of the pass, or run again later, never asks them a second time. A line still wrong
after its retake is reported. The audit decides which take stays: a retake it no longer finds
wrong always replaces the earlier take; when both are still found wrong, the one whose
findings weigh less stays, and the take check's score only breaks a tie. A line that keeps
its earlier take (still in the cache: nothing is made again) is counted in the pass's line
`N line(s) keep their earlier take: their retake is found wrong too (… with a heavier
finding, … as heavy and scored lower)`; a later retake of it gets new seeds. A retake you
ask for (`--retake`, `fullcast audit --retake`) always replaces. A line whose take you asked
for with `produce --retake` (the local page's "Make it again now" included) is never retaken
automatically by a later run while that take is the one in place (noted in the state file;
a new plan of the line, or a new `--retake` of yours, ends it): the audit still reports it,
and the pass says `N line(s) found wrong keep the take you asked for`. To ask again, after
listening, use `--retake`.

## Resuming

Run the same command again. Each step that ran on the whole volume notes, in
`build/produce/<vol>.json`, a fingerprint of what **it** reads and writes, never of the step
before it ("by content": the bytes are hashed; "by time": the size and modification time):

| Step | Fingerprint |
|---|---|
| `check` | by content: every `.toml`, `.json`, `.tsv` file of the project folder (`project.toml`, `cast.json`, `characters.json`, `lexicon.tsv`, `nuances.tsv`, `checks_accepted.tsv`), every file of `annotations/<vol>/` and `text/<vol>/`, each reference's transcript; by time: each reference audio and LoRA file; the fullcast and cache-key versions |
| `plan` | what `check` reads, the content of `retakes/<vol>.json`, and the plan it keeps, `build/produce/<vol>.plan.json` (each take's key, segment ids and pause) |
| `generate` | the content of the plan kept; by time, every take and its record |
| `audit` | the same, and the content of the audit's details file |
| `retakes` | the content of the audit's details file and of `retakes/<vol>.json`, the lines the pass already asked |
| `assemble` | per chapter: its takes, segment ids and pauses in the plan kept; by time, those takes and their records, the chapter and its timeline |
| `relisten` | per chapter, by time: the chapter, its timeline, every file of its extracts folder |
| `music` | for each chapter with a music plan, in the book's order: the chapter's print ([music](music.md)) and, by time, its `CC.mix.flac` and `CC.mix.json`; a constant without a plan. A mix deleted or replaced makes the step run again |
| `m4b` | by time: every chapter and timeline, the cover, the book; the tags (except `grouping`, the series, which never makes a book again by itself), the chapter titles, the language and the encoding settings. In the `mix` mode, also the mode, the input each chapter is taken from (voice or mix, its mix by time), the silences, the channels, the rate and the bit rate: the two modes never share a fingerprint, so a book with music is made again in mono by `--no-music`, and the next plain run makes it in stereo again, nothing mixed again. With bookends, the `mix` mode also counts, by value, the book's order, the gap at each boundary and the chapters measured; the `voice` mode counts the chapters of the text only. A volume without music keeps the fingerprint it had before the music |
| `copy` | `output_dir`; by time: the book and the library copy |

A step whose fingerprint has not changed is skipped, and says so (`skipped (inputs
unchanged)`). A step that runs again and leaves the same output makes no later step stale:
a change that does not change the sound (`read_up_to`, the `[gpu]` settings, another
volume's cast) re-runs only `check` and `plan`, which leave the same plan, and nothing after
them. The assembly and the extracts go chapter by chapter: a chapter whose takes, pauses and
files did not change is left alone (`assemble: vol03/07: unchanged`), so a line changed in one
chapter makes that line's take, that chapter and the book again, not the other chapters.
Several chapters are assembled at once, one per core but one, at most six; each take's
loudness gain was measured when the take was made and is read from its record.
Large files are only looked at (size and modification time), never read, so a finished volume
run again takes seconds: no plan, no worker, no container.

A failing step stops the chain: the command prints the error, the step, and the command to
resume. A step that failed has no fingerprint, so the next run starts there. Within the
generation, the takes already made are kept: only the missing ones are made again. Within the
assembly and the extracts, the chapters done are kept.

**Stop and pause.** `build/control.json` (`{"command": "stop"}` or `"pause"`) is read
between steps, between chapters, and by the worker between takes. Chapters are assembled
several at once: there, it is read when the next chapter would start, so the chapters
already started (up to six) are finished first. A stop ends the run as a
failing step does, with the command to resume. A pause frees the GPU and waits for `"run"`.
A stop still in the file when `produce` starts was left by an earlier run: it is cleared, and
said, unless `fullcast status` shows another command at work, for which it is meant: then
`produce` does not start; a status left at work by an earlier `produce` of the same volume
is not one (that run is over: this one holds the volume's lock).

One `produce` of a volume runs at a time: `build/produce/<vol>.lock`. A run holds it with a
lock of the operating system on the file, which the system drops when the process ends,
however it ends; the file also names the run (pid, machine, start time), readable while
it runs. A lock file left by
a run that was killed on this machine is recognised, cleared, and said in one line (`note:
build/produce/vol03.lock was left by a run that was killed (pid 4242, ...); cleared`); a pid
reused since by another program changes nothing. A lock held by a live run is refused, and
so is one written on another machine (through a shared folder, its run cannot be seen from
here) or by an older `fullcast` (a bare pid): remove that file only once you know no run
uses it.

`fullcast status` shows the step running (`produce.generate`, or
`produce.generate:synthesize` while the worker makes takes). When the `produce` that wrote
the status is no longer running (killed, or the machine stopped), it says so under the
activity line, and `fullcast status --json` gives `"running": false` (`true` while it runs;
`null` when it cannot be told). The same holds for the status of `generate`, `assemble` or
`audition`: the status records the process that wrote it and when that process started, so
a command killed in the middle is shown as no longer running (and a stop it left in
`build/control.json` no longer keeps `produce` from starting), even when its process number
was given to another program since (after a restart of the machine). Where the start of a
process cannot be read (a system other than Windows and Linux, a refusal, or a status
written by an older version), a live process number is taken as the writer, as before.

## The computer stays awake

On Windows, the computer does not go to sleep on its own:

- **during the whole of a `fullcast produce`**, from its start to its end, started in a terminal
  or from the page: the steps without the GPU (assembly, music, the m4b, the copy), a pause, a
  game the guard waits for, and every volume of a queue;
- **while any other command holds the GPU**: `fullcast generate`, voice trials, and the parts of
  the preparation of media items and of the cutting of clips that use the card.

A command run alone that does not use the GPU is not covered (a music mix, the extraction of
media items), nor are the parts of a command that leave the card free: the computer may go to sleep
during them.

The screen may still turn off, and there is nothing to set. The request ends with the work,
however it ends (an error, Ctrl+C). Closing the lid, the power button and "Sleep" in the menu
still put the computer to sleep.

On any other system, nothing is done: turn automatic sleep off before a night of work.

## Several volumes in a row

`fullcast produce vol07 vol08 vol09` makes the volumes in the order given, each in a process of
its own, as `fullcast produce <vol>` would. The GPU is not left idle: the next volume starts as
soon as the one before needs the card no more (its retake pass is done), so it generates while
that one is assembled, mixed, encoded and copied. At most two volumes are in flight: a third
waits for one of them to end. Every line is printed behind its volume (`vol08: ...`).

- **A volume that fails** is said at once (`vol08: failed (exit code 1)`), and the queue goes
  on with the next.
- **The end** is one line per volume (`finished`, `failed`, `stopped`, `not started`), then,
  unless all finished, the command that resumes the queue. The command succeeds only when every
  volume finished.
- **Stop and pause** (`build/control.json`) act on every volume in flight. After a stop, the
  queue starts no other. Ctrl+C does the same: the volumes in flight have 90 s to end, then
  they are killed.
- **Resuming**: run the same command again. Each volume skips what is done; the queue keeps
  nothing of its own on disk. A queue killed outright leaves its volumes in flight to go on,
  possibly until their next printed line; while one still runs, running the command again
  refuses that volume (its lock) and goes on with the others.
- **Options**: `--until`, `--no-music`, `--no-auto-retakes`, `--project` and `--dry-run` (each
  volume's in turn) apply to every volume. `--chapters`, `--voices` and `--retake` name a part
  of one volume and are refused with several, as is a volume named twice.
- `fullcast status` shows the step of the volume that wrote the status last.

To shut the computer down afterwards, chain the system's own command:
`fullcast produce vol07 vol08; shutdown /s /t 60` in PowerShell, `; shutdown -h now` on Linux.

## The GPU guard: a game pauses the work

While the GPU makes takes, the guard reads how much each program uses the NVIDIA card. When
another program uses it a lot (a game), the work pauses as for `"pause"`: the takes in
progress finish, the GPU is freed, and the work resumes once the program has been quiet for
120 s. The waiting time is counted as waiting, not as the step's work (see the report).

- `fullcast guard on` and `fullcast guard off`: the switch, for every project of this user on
  this machine. It lives in the machine's settings file (see [formats](formats.md), section
  15) and is read at every reading, so a run already going follows it within seconds.
- `fullcast guard status [--project <folder>]`: the switch, the thresholds, whether the
  probe can see the card; with a project (or from its folder), the rule its runs apply and
  what its old `[gpu]` keys still do. A settings file that cannot be read is said there, and
  by every run when it starts (`note: ...` and the event `guard_settings_unreadable`): it is
  not taken as "never set": until you correct or delete it, the guard is on with its default
  rule, and `fullcast guard on|off` refuses to write over it. A file that cannot be written
  (read-only) is refused in one line too, and the switch is left as it was.
- `fullcast guard watch [--seconds S] [--project <folder>]`: prints each reading live (every 3 s): the programs on
  the card with their use and memory, those left out, our engine's own use, and what the rule
  decides (`clear`, `busy`, `blind`). Run it while playing to see where your games stand.

**The rule.** One reading every 3 s. A program counts as busy at 25 % of the card's `3D`
engine or more, or with 1.5 GB of the card's memory and at least 5 % of `3D`, on 3 readings
in a row. Left out: our own engine, the desktop's compositor (`dwm.exe`), the System process
and `csrss.exe` on Windows, the display server on Linux. These numbers come from one
Windows machine: a plain desktop stays under 4 %, a browser playing a video under 10 % and
0.7 GB, our engine at full use is left out. No game was measured: if one of yours is missed
or a program pauses the work for nothing, change the thresholds, or name the program in
`always_busy` or `ignore`, in the machine's settings file.

**When it cannot see** (the counters are missing, no NVIDIA card, a system without a probe),
the guard says so once (event `guard_blind`, `guard: "blind"` in the status, a line under
the activity in `fullcast status`) and never pauses for it; a blindness that comes back
after the guard could see again is said again. The names in `always_busy` still count while
they run. Without the names of the processes (Windows) or the control group of a process on
the card (Linux), our own engine could not be told apart: the guard is blind then too.

**How it reads the card.** On Windows, the performance counters of the GPU (no
administrator rights), on the NVIDIA adapters only: our engine shows as
`fullcast-engine.exe`, or with Docker as `vmwp.exe` (the WSL2 virtual machine, left out with
everything else in WSL2). On Linux,
`nvidia-smi pmon`, with the processes of containers left out (any container, not only
ours, as WSL2 is on Windows): **not tested on real hardware**. When the probe fails, the
guard is blind and tries again (once a minute on Windows, at every reading on Linux); the
work goes on. After a wait for the GPU lock, a program that started meanwhile is confirmed
over the readings the rule asks for before the engine is started.

**Older projects.** `pause_for_games` and `games` under `[gpu]` in `project.toml` are
superseded and still read without error. While the machine's switch was never set,
`pause_for_games = true` turns the guard on for that project's runs (it keeps its
protection); once you set the switch, on or off, it wins over every project. The names in
`games` still pause that project's work while they run, whenever the guard is on (with the
guard off, nothing pauses, that list included); to stop that, remove the `games` line. A run
says so once (`note: ...` and the event `guard_project_keys`), and `fullcast guard status`,
`fullcast guard watch` and the page's Guard tab show the same rule as the run. The guard's events: `guard_paused` (the program in `details`, its
`pid`, `percent`, `memory_gb`), `guard_resumed` (`seconds`, `switched_off`), `guard_blind`
(`reason`), `guard_settings_unreadable` (at a run's start: the machine's settings file
cannot be read, the guard is on with its default rule).

## Options

- `--chapters 1,2`: only these chapters. Runs up to `music` (which mixes those chapters only). Records no step (the next
  full run checks every step again), never makes an m4b (a book needs the whole volume), and
  leaves the volume's audit file alone (its counts are shown, not written). A chapter that
  did not change is left alone, as in a full run.
- `--voices A,B`: only the takes of these voices. Runs up to `retakes` (the chapters need
  every voice), with the same limits.
- `--retake 07/0042`: ask a retake of segment `0042` of chapter `07` before the steps (as
  `request_retake`: every take that reads that segment). Repeatable. A chapter number that
  names several chapters is refused. Every value is checked (chapter and segment found)
  before any is asked: one that is wrong asks none. Once asked, the command printed to
  resume does not repeat them; if asking failed, it does.
- `--no-auto-retakes`: the retake pass asks no retake; it only says how many lines the audit
  found wrong. The local page's "Make it again now" uses it, so that no automatic retake
  replaces the take you asked for.
- `--no-music`: the `music` step is left out of the run (nothing recorded nor forgotten for
  it) and the book is made of the voice alone, in mono, as a volume without music. A plan
  in error then never holds a volume back. It is not a partial run: the other steps record
  their fingerprints. The next plain run judges the music step on its inputs alone and runs
  it (a plan still in error is refused again). The command printed to resume keeps it; it
  cannot go with `--until music`.
- `--until STEP`: stop after this step, its fingerprint recorded; the next run goes on.
- `--dry-run`: make and write nothing. Says from which step a run would start, how many
  takes are to make, their minutes of audio, and about how long the generation would take,
  with what that rests on. The estimate rests only on earlier generations of this project by
  `fullcast generate` or `produce` of 10 takes or more, timed from their first take made: an
  engine start (the median of theirs) plus the audio at their pace. Their times leave out
  what the worker session spent waiting: a pause (`build/control.json`), a game (the GPU
  guard), and the GPU
  taken back after either (the run's `generate_end` event gives it as `idle_seconds`); the
  engine start again after such a pause, about 40 s, stays counted. An audition, a run of
  fewer takes, or a run made before `fullcast` recorded these times does not count: the wait
  for the GPU and the engine start would weigh as if they were generation (an audition of 2
  takes, 330 s of it waiting for the GPU, once made 2 min of audio look like 172 min).
  Without a comparable run it says so and gives a range: 0.5 to 2 s of audio per second
  after an engine start of about 40 s. A wait for the GPU is never counted.

Options are command options or `project.toml` keys, never environment variables.

## What is refused

- A volume with an error in `fullcast check`, a main voice not approved included: nothing
  starts, not even a container.
- A take that failed: the generation stops after the others, and so does the chain.
- An incomplete audit (takes not made).
- An m4b with a chapter missing, or a chapter not assembled from the current takes.
- Overwriting a book: an earlier, different `build/m4b/<vol>.m4b`, or copy in `output_dir`,
  is archived first ([formats](formats.md), section 12); a book made again the same is left in
  place and not archived twice.
- A second `produce` of the same volume while one runs, or while a lock written on another
  machine is there.

## The report

Each step prints a line as it goes; the numbers of these lines count different things, and
the report at the end is the one to give:

- `generate`: the takes this run made, and how many of **those** were kept under the
  threshold. Takes made before (by an audition, whose examples are takes of the volume, or by
  an earlier run) are not in it, nor are the retakes.
- `audit`: the warnings (words maybe said wrong), the takes to retake and the speech tags
  spoken alone, in the details file it writes. Every line of `produce` counts them as that
  file holds them: one entry per take, so a line cut into two takes and found wrong counts 2
  (the retake pass asks it once: its `line(s) asked again` counts lines). The retake pass audits again after its takes
  and writes that file again: its `retakes:` line gives the counts of the file as it is left,
  which may differ from the first ones (a new take brings its own warnings).
- `relisten`: per chapter, the extracts written, and per kind how many extracts hold one; an
  extract of two kinds counts in both, and one extract holds every neighbouring place (two
  takes under the threshold a line apart are one extract).

The report counts the volume as it is left. At the end: each step's working time, or that it
was skipped, with its waiting time apart when it waited
(`generate: 120.4 s of work, 229.0 s waiting (GPU lock, pause or game)`): the wait for the
GPU lock while another job holds it, a pause (`build/control.json`) and a game
are not the step's work. The state file (`build/produce/<vol>.json`, `seconds` and
`waited_seconds` of each step) and the `produce_step` events keep the two the same way. The
engine start after such a wait stays in the working time. Then the takes of the chapters kept
below the threshold, whichever run made them, with their segment ids by chapter (their
extracts are in `build/relisten/<vol>/`): a take read at two places counts twice, and a line
and its speech tag are two takes of one segment id. Then the audit as its file is left:
`audit: N warning(s), N take(s) still found wrong, N speech tag(s) spoken alone to listen to`,
0 included, and the file. A partial run (`--chapters`, `--voices`) writes no audit file: its
report gives the counts of its own audit, of the chapters or voices it ran, and names no
file. Then the lines read with a fallback written in `cast.json`, by
voice. Past `read_up_to`, the screen, the state file, the status and the
events hold numbers, step names and paths only; voice names and anything else from the book
go to `build/private/`.

## Lines of the worker log that look wrong

The worker log (`build/logs/` or `build/private/logs/`) holds numbers, the tracebacks of
the errors it met (which may name files or quote a line's words: past `read_up_to` it is
under `build/private/`), and these lines:

- `worker: N multiprocessing semaphores still held at exit: ...`, followed by Python's own
  `resource_tracker: There appear to be N leaked semaphore objects to clean up at shutdown`.
  The worker ends at once (without Python's clean-up, so that it never hangs at its end); a
  library may still own a few interprocess semaphores then, and the resource tracker reports
  and removes them; the container's end takes everything anyway. Harmless: nothing is lost,
  the GPU is already free. The first line names what holds them (type and module), to report
  if it grows from one run to the next.
- `check models: preload failed: ModelError: the model engine was stopped while it started`:
  a pause, a stop or the end of a short request came while the check models were starting;
  they are started again when needed.
- `check models: ended at once: a call was still running when they were stopped`: a stop
  (a pause, a stop, the end of a request) came while a call of the check models (a
  transcription, or their loading) did not end within 2 s; their process was killed. Their
  memory is freed all the same; the resource tracker may then report one or two leaked
  semaphores, also harmless. Stopped between two calls, they end by themselves and say
  nothing.
- `check models: their process did not end by itself once told to; killed`: they were told
  to end and had not after 15 s; to report if it is seen.
- How long a stop takes: measured on the card while takes were being made, a stop or a
  pause freed the GPU lock in 4.2 to 6.2 s. The longest a healthy stop may take, each engine
  within its own timeouts, is about 68 s (`STOP_BOUND` in `fullcast/worker/main.py`): the
  worker then ends itself without waiting, and the host waits that long for it (then 10 s
  more) before it removes the container. A signal or a lost host ends it within 15 s.
- `loading interrupted by pause` (or `stop`, `game`), written by the host in this log: the
  stop or pause came while the worker encoded references or started the speech engine,
  which cannot be interrupted. Nothing is being made then, and every reference already encoded is kept:
  the worker's container is removed at once, which frees the GPU within seconds, and the
  next run (or the end of the pause) starts it again. A request whose engine already runs
  and whose references are encoded is never removed this way: the worker honours the stop
  or pause itself.
