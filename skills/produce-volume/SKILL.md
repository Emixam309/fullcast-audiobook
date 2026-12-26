---
name: produce-volume
description: Use when the owner wants a volume of a fullcast work made into an audiobook (summaries, annotation, review, checks, generation, m4b), or several volumes in a row, or to finish or resume a volume after a cut, a crash, a reboot or an earlier session that stopped in the middle.
---

# Produce a volume

You lead one volume from its imported text to its m4b. The plugin's agents do the reading
(summaries, annotation, review), `fullcast` does everything mechanical (checks, takes, retakes,
assembly, m4b), the owner decides at the stops below. You launch, check what came back, and
tell the owner where things stand. Never write a summary, an annotation or a review yourself.

**Before anything:** the plugin folder is `${CLAUDE_PLUGIN_ROOT}`. Read
`${CLAUDE_PLUGIN_ROOT}/skills/reference/setup.md` and do its checks (the engine is needed from casting
on). Then look at where the volume stands (next section) and start there: a volume is
often half done.

## Resuming after a cut

Whatever happened before (a crash, a reboot, a session that ran out), find the state from what
exists, never from memory, and never start again: never delete `build/`, the takes, the
annotations or the review files, and never pass `--force` to get past a refusal. (The one use
of `--force`, rebuilding a reviewed chapter inside the review, is the volume reviewer's:
`${CLAUDE_PLUGIN_ROOT}/skills/reference/annotation-guide.md`, section 1. A chapter left half rebuilt
resumes at step 3.)

1. `fullcast status --project <folder> <vol>`: the command at work, if any, and the last step.
   If a command is still at work, wait for it or ask the owner; never start a second one. A
   status that says its run is no longer running was left by a killed run: go on.
2. Look at the files of the volume and start at the first line of this table that applies:

| What exists | Next |
|---|---|
| a kept chapter of `text/<vol>/chapters.toml` without `annotations/<vol>/<CC>_summary.md` | step 1 for those chapters |
| no `annotations/<vol>/volume_summary.md` | step 1, volume summary |
| a kept chapter without `<CC>.json`, or whose `fullcast annotate validate <vol> <CC>` shows an error other than `unknown_voice` | step 2 for those chapters (a `<CC>_decisions.tsv` left behind: try `fullcast annotate apply <vol> <CC>` first; if it refuses, the annotator finishes it) |
| no `volume_review.md`, or chapters without `<CC>_review_notes.md` | step 3 (the volume reviewer skips chapters already reviewed) |
| questions in `volume_review.md` not answered: the review rows they name are still `proposed` in `<CC>_review.tsv` | step 3, the owner's answers |
| the review of the volume is complete, `vault-store/vault.toml` exists, and either `vault-store/<vol>/merged.json` is missing (look only whether it exists) or `fullcast vault status` lists `<vol>` under `not merged yet`, `to merge again`, `pending extracts` or `chapters without extract` | the Vault block of step 3, then the next line of this table |
| anything else | `fullcast produce <vol> --dry-run`: it says from which step a run starts and how many takes are left |

3. A `build/produce/<vol>.lock` left by a run that was killed is cleared by `produce` itself,
   which says so; so is a stop left in `build/control.json`. `fullcast status` says when the
   run that wrote its status is no longer running. If `produce` still refuses the lock (a
   live run, or one written on another machine), ask the owner.
4. Generation cut in the middle: run the same `fullcast produce <vol>` again. Takes already
   made are kept, steps whose inputs did not change are skipped, and the retake pass never
   asks a line twice. For a queue of several volumes (step 6), the same command, all its
   volumes.

## Steps

Launch every agent with the prompt it states (`<vol> <CC>` or `<vol>`) plus the work folder,
and tell it the full path of `fullcast` if it is not on the PATH (setup). Agents of one step
run in parallel: launch them all in one message.

**Vault upkeep.** If `vault-store/vault.toml` exists and `<vol>` is past `read_up_to`, run `fullcast vault status` before step 1; when its last line is `past the boundary: upkeep needed`, launch one `fullcast:vault-keeper` with the single word `upkeep`, with no volume, and never tell the owner which volumes.

1. **Summaries.** One `fullcast:summarizer` per kept chapter without a summary, in parallel;
   then one more with `<vol>` alone, for the volume summary (it adds new speakers to
   `characters.json`).
2. **Annotation.** One `fullcast:annotator` per kept chapter without a valid `<CC>.json`, in
   parallel. Each applies and validates its own chapter.
3. **Review.** One `fullcast:volume-reviewer` with `<vol>`: it launches a
   `fullcast:chapter-reviewer` per chapter in parallel, arbitrates, applies and writes
   `annotations/<vol>/volume_review.md`. If it says it could not launch agents, launch the
   chapter reviewers it lists yourself, in parallel, then the volume reviewer again. Wait for
   answers through the Local page procedure below or ask in chat without the page (stop).
   Apply the answers: set the rows `accepted` or
   `rejected`, run `fullcast annotate review <vol> <CC>` and
   `fullcast annotate validate <vol> <CC>`; an answer meant to last goes into `decisions.md`
   in the owner's words; terms go into `lexicon.tsv` only with the owner's yes. A question
   tied to no `proposed` row (a term, a reading of the text) answered "keep as it is" needs
   no command: note the answer in `volume_review.md` under its question, and in
   `decisions.md` if it is meant to last.

   **Vault.** Only if `vault-store/vault.toml` exists: once the answers are applied, launch one `fullcast:vault-keeper` with `<vol>`; it merges the volume, then writes the reading view with `fullcast vault view`. If it says the merge was refused because an earlier volume is not merged, go on with step 4 all the same: the vault never stops a production; tell the owner at the end and offer the `keep-vault` skill.
4. **Checks.** `fullcast check <vol>`. Errors stop the volume: fix them through the step they
   come from (an annotation error: the annotator or a review row; a voice: step 5). Warnings
   are the owner's to settle (fix, or accept in `checks_accepted.tsv`, see
   `${CLAUDE_PLUGIN_ROOT}/skills/reference/checks.md`). Optional, when the owner has a word list of the
   book's language: `fullcast lexicon census <vol> --from <code> --words <file>` lists the
   foreign words to respell; past `read_up_to`, never tell the owner the words of its private
   file.
5. **Voices.** `fullcast cast check <vol>`. Anything missing: follow the `cast-voices` skill,
   with its own stops (references, fallbacks, the owner's approval after listening).
6. **Generation to m4b.** `fullcast produce <vol> --dry-run`, and tell the owner the takes, the
   minutes of audio and the time it estimates; wait for the owner's yes. Then
   `fullcast produce <vol>`, in the
   background: it runs for hours and holds the GPU. Follow it with
   `fullcast status --project <folder> <vol>`; on an error it prints the step and the command
   to resume (see the previous section). See `${CLAUDE_PLUGIN_ROOT}/skills/reference/produce.md`.

   You still lead one volume at a time up to its checks and voices. When several volumes are
   ready (annotations reviewed, `fullcast check` and `fullcast cast check` clean, voices
   approved), launch them together: `fullcast produce <vol> <next vol> ... --dry-run` for the
   estimate of each, the owner's yes on the whole list, then
   `fullcast produce <vol> <next vol> ...` in the background. Never add a volume the owner did
   not name. A volume that fails is named in the recap and the others go on; the same command
   resumes; a stop acts on every volume in flight; report each volume as in step 7.
7. **Report.** From the report at the end of `produce`, not from the lines of its steps
   (each counts something else: `${CLAUDE_PLUGIN_ROOT}/skills/reference/produce.md`, "The report"): the
   m4b path (and the copy in `output_dir`), each step's time, the takes kept under the
   threshold with their segment ids by chapter and their extracts in
   `build/relisten/<vol>/`, the audit (its warnings, the takes still found wrong, and the
   speech tags spoken alone, 0 included: say the number), the lines read with a fallback.
   Ask the owner to listen; their remarks go through the `listening-feedback` skill.

## Where the user decides

- The owner answers the questions in `annotations/<vol>/volume_review.md`, and decides what
  goes into `decisions.md` and `lexicon.tsv`.
- The errors and warnings of `fullcast check <vol>`: errors are fixed before generation;
  warnings are settled by the owner.
- Missing voices, references and approvals: the `cast-voices` skill and its stops.
- Before the long run: the owner reads the estimate of `fullcast produce <vol> --dry-run` and
  says yes; wait for that yes.
- At the end: the takes under the threshold and the extracts to hear are reported to the owner,
  never hidden.

## Local page

Tell the volume reviewer whether the owner uses the page. For a readable volume, reuse its
one `choice` request for unresolved terms. If resuming without an id, check existing requests
before creating one. Apply submitted options or free responses to the matching review rows
as in step 3. Leave skipped questions open in the review. Use `listen` for extracts the
owner wants to compare. Check Follow-up before launching a job from the command line.

With the page, follow the request procedure in `${CLAUDE_PLUGIN_ROOT}/skills/reference/setup.md`.
Right after `fullcast request new <file.json>`, run `fullcast request wait <id>` as a
background command, without `--timeout`: the harness tells you when it ends, the moment the
owner submits. Go on with work that does not depend on the answer, or end your turn saying a
request waits in the page; when told, read `fullcast request show <id> --json` before acting.
Never poll in a loop. Where no command can run in the background: `--timeout 60`, or the
owner's word.
Exit 4 from `request wait`: the page hides that request (made before `read_up_to` moved): ask in chat, then close it.
Past `read_up_to`, or with no volume while it is set, a request must be `anonymous` to show
on the page (`request new` refuses it otherwise): check that nothing in it tells the story,
or ask without the page.
Route pending `fullcast remarks list` entries through `listening-feedback`.
Without the page, keep the same stops and ask in chat.

## Spoiler boundary

`read_up_to` in `project.toml` is the last volume the owner has read. For a later volume, all
the owner sees is numbers and paths only: your messages, your questions, the prompts you give
the agents, and the command output you show. The agents then ask no question; they decide with
the guide and write the details under `build/private/`, and so do the `fullcast` commands:
pass on counts and paths, never their contents. The agents' rules are in
`${CLAUDE_PLUGIN_ROOT}/skills/reference/annotation-guide.md`, section 2. Never read a volume after the one
being produced.
