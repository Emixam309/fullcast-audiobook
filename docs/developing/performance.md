# Performance

What was measured, on what, where the time goes, what was changed for it, what was tried and
removed, and what is not solved. Numbers only. Everything marked *extrapolated* was not
measured.

## 1. On what

One machine: Windows 11, one RTX 4080 16 GB (about 1.8 GB of it taken by the desktop), the
engine image of the time, 6 sequences at once. Two chapters of one real volume, called A (230
takes) and B (314 takes), generated from empty takes and timed per try; then the rest of the
chain on each chapter. The tool this one replaced made 43-45 takes a minute on the same machine.

## 2. Before the speed work

| | A | A, 8 sequences | B |
|---|---|---|---|
| Tries per take | 1.41 | 1.44 | 1.67 |
| Time to the first take (s) | 142.8 (references encoded) | 130.1 | 51.7 (references already encoded) |
| Takes per minute, from the first take | 38.7 | 38.6 | 35.9 |
| `generate` (s) | 500.5 | 488.5 | 577.3 |
| GPU memory peak (MiB of 16,376) | 15,843 | 15,941 | 15,524 |

| Group | Tries/s | Engine starved | Engine s/try | Engine out to verdict (median) | Engine-bound estimate |
|---|---|---|---|---|---|
| A, 16 steps | 0.87 | 0.85 | 4.36 | 22.6 s | ~1.25 tries/s |
| A, 10 steps | 1.71 | 0.69 | 2.73 | 8.7 s | ~1.6 |
| B, 16 steps | 0.88 | 0.89 | 3.68 | 21.7 s | ~1.42 |
| B, 25 steps | 1.03 | 0.76 | 3.53 | 19.8 s | ~1.47 |
| B, 10 steps | 1.64 | 0.80 | 2.17 | 11.7 s | ~2.4 |

"Starved": the share of the time the engine had free sequences while takes waited for a
verdict. Eight sequences brought nothing and took the card to 99.3 % of its memory.

Where the time went:

- **Judging, not the engine.** Whisper and ECAPA live in one process that answers one call at a
  time. It was busy 84-88 % of the run: per try 0.71-0.77 s of transcription and 0.13-0.16 s of
  speaker embedding, about 1.1 verdicts a second at most. A try spent about 15 % of its life
  in the engine and 20-23 s waiting for its verdict, most of it queued for a judging thread.
  The check models loaded at the first verdict: 19-24 s after the first group started.
- **References.** Every reference of the cast was encoded (309, 83 s) where the takes used about
  a quarter of them.
- **The retake pass** started the synthesis engine and the check models again: 59.1 s for 3 lines.
- **Assembly** measured every take's loudness again, one chapter after the other: 0.91-0.95 s
  per minute of audio; a chapter run again with `--chapters` took 7.8 s although unchanged.

## 3. Tried and removed: do not try these again blind

Measured on chapter A (same conditions), with verdicts checked bit-identical on 169 stored
inputs:

| Tried | A: `generate` | Takes/min from the first take | 16 steps tries/s | Transcription s/try | Embedding s/try | Check models busy | Starved | Out to verdict (median) |
|---|---|---|---|---|---|---|---|---|
| before | 500.5 s | 38.7 | 0.87 | 0.71-0.77 | 0.13-0.16 | 0.84 | 0.85 | 22.6 s |
| Whisper and ECAPA side by side (one thread per model in the check-model process) | 537.6 s | 29.3 | 0.623 | 1.54 | 0.89 | 0.975 | 0.934 | 36.2 s |
| the same, and two Whisper workers | 610 s | | | | | | | |

On B the side-by-side models took 736 s against 577. Next to the synthesis engine, running the
two models at once made each call much slower than the overlap saved. With two Whisper workers,
one transcript of 169 also differed from the one-worker result. Both were removed: the check
models answer one call at a time, and a test keeps it so.

## 4. What changed and was measured

| Change | Before | After (measured) |
|---|---|---|
| The check models load as soon as the synthesis engine is up | first verdict 19-24 s after the first group started | 15.8 s (section 5) |
| Only the references of the planned takes are encoded (another when a request needs it) | 309 references, first take at 142.8 s | 11 references, first take at 66.0 s |
| Each take's gain is measured by the worker when it stores it and kept in its record; chapters assembled several at once | assemble 23.3 s and 26.5 s | 6.3 s and 8.8 s |
| The session that generated stays open through the audit into the retake pass | 59.1 s for 3 lines | 27.9 s for 1 line (the synthesis engine still restarts, about 25 s, when the retake's step count differs from the last group's) |
| `produce --chapters` leaves an unchanged chapter alone | 7.8 s | 0.0 s |

The gains measured by the worker (Linux) differ from the host's (Windows) in the last bit on 49
of 233 takes (at most 1.1e-15); the chapter assembled with them has the same SHA-256 as the one
assembled with the host's gains.

## 5. The last measured run before the judging work

Chapter A, 6 sequences, empty `build/`, the code of section 4 (one check-model call at a time,
loading early, takes stored off the engine's thread):

| | A |
|---|---|
| `generate` | 424.4 s |
| First take | 66.8 s |
| Takes per minute, all in / from the first take | 32.5 / 38.4 |
| Tries per take | 1.44 |
| 16 steps: tries/s, engine starved, check models busy, median wait for a verdict | 0.889, 0.896, 0.953, 22.3 s |
| 10 steps: tries/s | 1.69 |
| First verdict | 15.8 s |
| GPU memory peak | 15,615 MiB |
| Retakes, 1 line, same GPU session | 32.6 s |
| Assemble | 6.8 s |
| An unchanged chapter, `produce --chapters` | 0.0 s |

The check models were still the limit: busy 95 % of the run while the engine had free
sequences 90 % of it.

## 6. Where a verdict's time goes

A profile of the judge on 169 stored judge inputs, the check models alone on an idle card: one
verdict costs 0.305 s of model time. Beside the synthesis engine, which shares the card, the
same calls take about three times as long (about 0.9 s).

| Part | s per try | Share | With the take's length |
|---|---|---|---|
| Transcription: encoder pass over one padded 30 s window | 0.087 | 29 % | fixed |
| Transcription: decoding (beam 5; the temperature fallback fired on 1 window of 201) | 0.089 | 29 % | grows |
| Language detection: a second feature pass and a second 30 s encoder pass, on lines of 3 words or more | 0.075 | 25 % | fixed |
| Speaker embedding: one forward per clip, about 6.8 clips per try (the take and its 1.2 s windows) | 0.044 | 14 % | grows |
| Word timestamps | 0.003 | 1 % | |
| Features, resampling, Python | 0.006 | 2 % | |

The language detection serves one refusal only (`wrong_language`: 1 try in 523 on one chapter,
none on the other). A check that needs no model (cut end, dull end, noise, pitch, length)
had already refused 17.6 % and 25.6 % of all tries before their transcription ran.

## 7. The judging work, measured

None of these changes a verdict:

- **One encoder pass, not two.** The language probabilities come from the encoder output the
  transcription computes for the take's window (handed to the model's language head), not from
  a second feature and encoder pass. Same threshold, same refusal code. The detector now sees
  the transcription's window, whose features end one frame earlier.
- **No transcription for a try that cannot be kept.** The checks that need no transcript run
  first; a try they refuse is transcribed only when its score decides something (it may be the
  line's best as the line ends, the fallback seeds depend on it, or it may still rank above
  another try that may be kept): the take kept, its score and its codes are those of before
  ([checks](../../skills/reference/checks.md)).
- **`[engine] batch_voice_windows`** (off): the windows of a take in one ECAPA forward; 0.007 s
  per try, distances moved by up to 3.5e-4 (3e-4 on the replay below), no refusal changed on
  the 169 inputs. Off by default because the numbers move; no chapter was run with it.

Verdicts, the judge before and after on the 169 stored inputs, real models: 168 identical
(verdict, score, codes, kept audio, transcript); the 169th is a try whose transcript already
varied between two passes of unchanged code (refused both times). One encoder pass per
transcribed window (201 for 201 transcriptions, 361 before); the library's own language
detection called 0 times (160 before); the project language's probability moved by at most
0.0137 (the refusal margin is 0.05); no `wrong_language` changed. Every try left untranscribed
gave, once transcribed, exactly the verdict of the plain pass.

Chapters A and B, 6 sequences, empty build:

| | A before | A after | B at the start of the speed work | B after |
|---|---|---|---|---|
| `generate` | 424.4 s | **378.1 s** | 577.3 s | **490.6 s** |
| First take | 66.8 s | 69.3 s | | |
| Takes per minute, all in / from the first take | 32.5 / 38.4 | **36.5 / 44.5** | — / 35.9 | — / **44.2** |
| Tries per take | 1.44 | 1.435 (27 kept under the threshold) | 1.67 | 1.634 |
| 16 steps: tries/s | 0.889 | **1.031** | 0.88 | **1.08** |
| 16 steps: engine starved, check models busy | 0.896, 0.953 | 0.758, 0.941 | 0.89 | 0.80 |
| 16 steps: transcription, embedding s per try | 0.884, 0.183 | **0.708**, 0.198 | | |
| 16 steps: median wait for a verdict | 22.3 s | 18.0 s | | |
| 25 steps: tries/s (engine starved) | | | 1.03 (0.76) | **1.34** (0.51) |
| 10 steps: tries/s (engine starved) | 1.69 | **2.196** (0.615, busy 0.855) | 1.64 (0.80) | **2.04** (0.71) |
| First verdict | 15.8 s | 14.1 s | | |
| Tries judged without their words / transcribed later / never | | 64 / 28 / 36 of 336 | | — / — / 67 of 516 |
| GPU memory peak | 15,615 MiB | 15,291 MiB | 15,524 MiB | 15,241 MiB |
| Retakes in the session that generated | 32.6 s, 1 line | 36.3 s, 2 lines | | |
| Assemble; an unchanged chapter again | 6.8 s; 0.0 s | 7.4 s; 0.0 s | | |

B's speech tags: 2.5 tries per tag, 7 kept under the threshold, none said alone.

Replayed beforehand on the recorded tries of the earlier runs (speech-tag lines left out, they
are never deferred): on A, 58 of 324 tries refused that way, 23 transcribed later, 35 not
transcribed (11 %); on B, 137 of 508 tries (4 speech-tag lines and their 15 tries left out),
57 later, 80 not transcribed (16 %). The runs above gave 36 of 336 and 67 of 516.

Judging is still the limit at 16 steps (check models busy 0.94, the engine starved three
quarters of the time); at 25 steps it is close to switching: the engine is starved half the
time.

## 8. Ruled out by measure

On the 169 stored inputs, each against the settings in use:

| Tried | Why not |
|---|---|
| Beam 1 (with or without the temperature fallback) | 12-16 % faster, but 38-40 transcripts changed and 2 refused tries became accepted |
| `without_timestamps` | slower (0.48 s against 0.30), 82 refusal codes changed, 16 accepted tries refused |
| int8 (`int8_float16`) | no gain; 1 refused try became accepted |
| Word timestamps off | 3 ms saved; 12 speech-tag verdicts broken (the tag cut needs word times) |
| Voice activity filter | slower; 3 codes changed |
| `condition_on_previous_text` off | no gain: one window per take, no previous text |
| Half-precision speaker embeddings | slower one by one, no gain batched |
| Two transcription workers, or Whisper and ECAPA side by side | slower (section 3); one transcript of 169 differed |

## 9. What is left

- **The cost of sharing the card.** Each model call is about three times slower beside the
  synthesis engine than alone. Not explored (stream priorities, a fixed share of the card).
- Transcribing two waiting tries in one batch saves about 0.03 s per try, but needs custom code
  around the library and changed 1 decode of 24 at a batch of 4: not done.

## 10. A whole volume, *extrapolated*

From the two chapters of section 7 only: about 78 min for a first generation of a 3,735-take
volume (about 100 at the start of the speed work), against 83-88 min for the tool replaced.
After the generation, with the assembly measured at about a third: about 7 min. None of these
was measured on a whole volume.

## 11. Never measured

- A whole volume in one run.
- Another card, a card with less memory, Linux on real hardware.
- `[engine] batch_voice_windows` on a chapter (replayed only).

## 12. Reading a run

The worker log (`build/logs/` or `build/private/logs/`) holds mostly numbers, and the
tracebacks of the errors it met (which may name files or quote a line's words: past
`read_up_to` it lives under `build/private/`). The lines to read:

- one `try timing` line per try: `steps`, `try`, `audio_s`, `engine_s` (in the engine),
  `queued_s` (waiting for a judging thread), `judge_s` (the verdict), `transcribe_s` and
  `embed_s` (in the models), `model_wait_s` (waiting for the check-model process),
  `verdict_s` (from the engine to the verdict) and `accepted` (1, 0; -1 when judging failed);
  `unheard` 1 on a try refused on its sound or voice and not transcribed; the try that ends
  its line also has `gain_s` (measuring its gain) and `store_s` (storing it, gain included),
  done off the thread that feeds the engine;
- one `transcribed later` line each time a line needs the words of such tries: `tries`,
  `steps`, `queued_s`, `judge_s`, `transcribe_s`, `embed_s`, `model_wait_s`;
- one `synthesis stats` line per step-count group: `tries`, `wall_s`, `starved_share`,
  `idle_s`, `most_waiting`, `first_verdict_s`, `first_result_s`, `model_calls`,
  `model_busy_s`, `model_busy_share`, `transcribe_s`, `embed_s` (the models' loading is not
  counted as their use), `unheard` and `heard_later` (tries judged without their words, and
  of those, transcribed later);
- `check models: ended at once: a call was still running when they were stopped`, or `...
  did not end by itself once told to; killed`, when stopping them needed a kill
  ([produce](../../skills/reference/produce.md#lines-of-the-worker-log-that-look-wrong));
- `worker: N multiprocessing semaphores still held at exit: ...` when objects still hold
  multiprocessing semaphores as the worker ends, with the type and module of what holds them;
  the resource tracker then prints `There appear to be N leaked semaphore objects`. Harmless
  ([produce](../../skills/reference/produce.md#lines-of-the-worker-log-that-look-wrong)).

## 13. The Windows engine, without Docker

The engine of `fullcast engine install` ([install](engine.md), section 4), on the machine of
section 1. The speech engine alone, 20 French sentences, 10 steps unless said otherwise, in
seconds of audio made per second:

| | Compiled graphs (what `fullcast` installs) | nano-vllm-voxcpm as published for Windows |
|---|---|---|
| 1 sequence | 3.43 | 0.51 |
| 6 sequences | 11.3-11.9 | 2.24-2.73 |
| 6 sequences, 16 steps | 9.64 | |
| 6 sequences, a LoRA | 9.3 | |
| 6 sequences, a reference of 38 s | 8.34 | |

The card's memory peaked at 12 to 13.5 GB. Whisper heard 97.6 to 99.2 % of the words, and the
similarity to the reference was 0.79, with and without the graphs.

**A whole chapter, both engines.** The same chapter (106 takes, 10 minutes of French, no LoRA),
the same code, from empty takes, one engine after the other. The Docker run was paused three
times by another program on the card and started its engine again each time: only its longest
group, made in one go, compares fairly.

| | Windows engine | Docker image |
|---|---|---|
| `generate` (s) | 293 | 469 of work (three pauses) |
| Audio per second, engine started (s) | 2.55 | 1.72 |
| The longest group (16 steps): seconds of audio made, refused tries included, per second | 3.73 (112 tries in 134 s) | 3.23 (108 tries in 149 s) |
| Tries per take | 1.80 | 1.73 |
| Takes kept under the threshold | 16 | 17 |
| GPU memory peak (MiB of 16,376) | 15,862 | 15,885 |

With another program using the card at the same time, the Windows engine fell to about 0.3 s of
audio per second (likely because the memory of both no longer fits): one more reason to leave the guard on.

## 14. The local page

Measured on a synthetic work: 26 volumes of 17 chapters, 14 of them read, 56,754 takes under
`build/takes/`, a lexicon of 730 rules, 80 tracks. Times of whole requests, on the machine of
section 1.

**What a volume has to listen to** (`GET /api/volumes/<volume>/to-listen`) aligned the words
expected and heard of each of its takes again at every request, and judged them again, though
nothing had changed. What was found of a take is now kept while its record, what it is expected
to say, the rules and the bound of its voice stay the same: 1.84 s before, 0.36 s after, for the
same answer (806 takes, 2.1 MB, most of what is left being its writing as JSON).

**A launch** read the whole work again: every take's record, then each volume planned and judged,
for results the server before had already worked out. They are now found again in
`build/cache/page_index.sqlite`, each for the sizes and times of the files it was made from. One
listing of `build/takes/` (0.25 s; asking for each file by its path takes about 1 s) says which
records are new.

| Work of the server after a launch | Time | Take records opened |
|---|---|---|
| without an index | 49 s | 90,365 |
| the first time, filling the index | 69 s | 75,136 |
| the index filled, nothing changed | 1.7 s | 0 |
| the index filled, 300 records replaced | 15 s | 484 |

The first time is longer because the marks beside the takes to listen to are now made ready too.
After new takes, only their records are read, and once more those of takes to be judged again;
but every volume's list of takes to listen to is made again from the index, since the bounds of
the voices depend on all the takes. The index takes 42 MB for this work.

First answer of each view, asked for as soon as the server starts:

| View | Without an index | Index filled |
|---|---|---|
| chapters of a volume | 3.3 s | 0.1 s |
| to listen to | 4.1 s | 0.6 s |
| music of a volume | 0.5 s | 0.1 s |
| voices of the work | 1.7 s | 0.1 to 0.3 s |
| music library | 2.8 s | 0.3 s |
| volumes | 0.4 s | 0.4 to 0.7 s |
| voices from the media | 0.5 s | 0.4 to 0.7 s |
| voices of a volume | 0.3 s | 0.1 s |
