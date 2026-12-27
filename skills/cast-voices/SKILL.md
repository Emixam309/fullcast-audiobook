---
name: cast-voices
description: Use when a fullcast volume has voices or emotions without a reference recording, when `fullcast cast check` or `fullcast check` reports missing voices, references, fallbacks or approvals, or when the owner brings recordings for a character, the narrator, or an emotion.
---

# Cast the voices

The voice model hears a character, and the emotion of a line, only through a short reference
recording. Casting gives each voice of a volume a reference for every emotion its lines use,
lets the owner hear them, and records the owner's approval. `fullcast` cuts, transcribes,
checks and plays; the owner listens and decides. Details: `${CLAUDE_PLUGIN_ROOT}/skills/reference/casting.md`.

**Before anything:** the plugin folder is `${CLAUDE_PLUGIN_ROOT}`. Read
`${CLAUDE_PLUGIN_ROOT}/skills/reference/setup.md` and do all its checks: `cast add` and `audition` need
the GPU and the engine.

## Steps

1. `fullcast cast check <vol>`: what the volume still needs, by kind (`voice`, `family`,
   `ref_file`, `transcript`, `approval`...), voice and key, with the number of lines. For a
   voice not in `cast.json` yet, each `voice` need names a key its lines read (their emotion
   family, or a forced `ref=`) with its number of lines: that list, voice by voice, is the
   recordings to ask for, before the first `cast add`. A `voice` need with no key is a name
   with no character in `characters.json`, or a character with no voice for this volume
   (its `voices` ranges leave this volume out).
2. **Who is main, who narrates.** (For a volume past `read_up_to`, see the spoiler boundary
   below: no names.) In `characters.json`, propose which characters are `main`
   (many lines, central to the story) and, if the book is told in the first person by one of
   its characters, that character as `narrator`; write them once the owner agrees. A book in
   the third person, or told by someone who is no character (the writer of a letter), has no
   `narrator` key, and nothing waits for one: what the key changes is in
   `${CLAUDE_PLUGIN_ROOT}/skills/reference/annotation-guide.md`, section 1. The voice `narrator` of
   `cast.json` and the main voices need the owner's approval after listening; minor
   characters do not.
3. **Recordings.** Follow the spoiler boundary below for unread volumes.
   Ask the owner where the recordings come from, and remind them to use only
   voices they have the rights to. When the owner already said where these recordings come
   from (in this conversation, or in `decisions.md`), do not ask again: say it back in one
   line (where from, under which rights or licence) and go on; ask only about recordings
   whose origin they did not give. A good reference: in the book's language, one speaker, no
   music or echo, about 8 s of whole sentences, played in the emotion wanted. For a minor
   character with few lines, a voice of its own or a borrowed one (`same_as` in `cast.json`):
   choose yourself only if the owner left it to you, and tell them which. Past the boundary,
   never choose: the owner decides from numbers (see "New voices past the boundary" below).
   **The voice bank first, for a minor voice.** Before asking for recordings, run
   `fullcast bank list --language <the work's>` (no bank folder set: go on without it, and say once
   that it exists). Propose the entries that fit, by label and description, and let the owner
   hear them (the page's Voice bank view, or the paths of `fullcast bank show <entry>`); once they
   chose, `fullcast bank use <entry> <voice>`: the work then reads them in the bank. Never choose
   for a main voice or the narrator without the owner. Past the boundary, propose by label and numbers only, with `--volume <vol>`.
4. `fullcast cast add <voice> <key> <audio>` for each reference, one per emotion key the lines
   use (`calm`, `anger`, a nuance, `register:shout`); `--from`/`--to` (seconds) to pick a
   passage. Read its output: a refusal says why and what to try; pass its warnings on to the
   owner (`end_unmarked`: Whisper wrote no sentence end, the end was judged on the silence;
   the owner listens to it). Never take `--as-is` to get past a refusal.
   - **A known transcript** (a corpus that ships its sentences, a text read aloud): give it
     with `--text-file <file>` or `--text "..."`, ending on its own final punctuation. It is
     checked against the words heard and written as given; a text that does not match is
     refused with both texts: show them to the owner, never edit the text to fit what
     Whisper heard. When the output says a transcript lies next to the recording, ask the
     owner whether it is the right one before giving it.
   - **Many references at once:** `fullcast cast add-many <table>` (a tab-separated table:
     `voice`, `key`, `recording`, and as needed `from`, `to`, `as_is`, `file`, `text`,
     `text_file`) adds them in one worker session. Write the table where you like; under the
     work's `voices/` folder keeps it with the references (that folder stays out of git).
     Its paths are relative to the table's folder, or absolute. Read its summary: each
     refused row says why; add those again once fixed.
   - **`as_is` or a window.** Recordings already cut to one passage (a corpus clip, a
     sentence or a few read on their own, ending on a silence): `as_is` yes (`--as-is`) is
     the first choice, so the tool keeps them whole and checks their start and end; it
     refuses one that does not end cleanly, and then a window chosen by the tool (no
     `as_is`, or `--from`/`--to`) is the way. A long recording (a chapter, an interview):
     no `as_is`, the tool proposes the window. Never take `as_is` to get past a refusal of
     a window.
5. `fullcast cast check <vol>` again until only `approval` needs are left, or needs the owner
   must settle (below). Never edit a reference's `.txt` by hand: `cast check` then warns
   (`transcript_changed_since_add`) and gives the `cast add` that verifies it again against
   the audio; run it from the project folder.
   After new voices were added, before a generation, `fullcast cast check <vol> --similar` also
   warns of voices a listener may take for one another (it takes the card: one GPU job at a
   time). It is a hint to hear, never a reason to change a voice without the owner: tell them
   the pairs (past the boundary, hidden ones are only counted) and let them listen
   (`${CLAUDE_PLUGIN_ROOT}/skills/reference/casting.md`, section 5).
6. `fullcast audition <vol>`: one folder per voice under `build/audition/<vol>/`, a reference
   file and an example line per key, and `listen.txt`. Tell the owner which files to hear;
   say which examples are marked under the quality threshold, and which read a line of
   another emotion (a key no line uses: `listen.txt` says so; those lines still need a
   reference or a fallback).
7. **Missing keys, after the audition.** The owner has now heard each voice: for each key
   still missing, they choose a recording (back to step 4) or a fallback (below). A
   fallback's lines are read with another reference and get no example by default: offer
   to hear them before the book is made, with
   `fullcast audition <vol> --voices <voice> --fallbacks` (one example per fallback; its
   takes are the book's own, reused by the generation). If the owner declines, say that
   those lines will first be heard in the book.
8. Use the Local page procedure below when the page is in use. In chat, after the owner
   listened and approved a voice, use its command from the audition listing. Use
   `fullcast cast approve <voice>` for shared recordings and add `--volume <vol>` when
   the block changes what the voice plays, including through a lender. A rejected voice
   goes back to step 3 or 4. When the owner is pleased with a voice they approved, offer to keep
   it for their next works: `fullcast bank add <voice> --describe "<how it sounds>" --rights
   "<where it comes from>"` (past the boundary, `--label` too: how it sounds, never who it is).
   Say first that its recordings move to the bank, which this work then needs
   (`fullcast bank detach --all` brings them back, before moving the work to another machine).
9. Done when `fullcast cast check <vol>` reports nothing.

## No silent fallback

A line whose emotion has no reference is not cast. Tell the owner, per voice: the missing
key, how many lines, and the options: another recording for that key (`cast add`), or a
fallback written in `cast.json` (`"fallbacks": {"fear": "worry"}`, to a key the voice has).
Write the fallback only after the owner chose that one, for that voice, and after the
audition of that voice (step 7), so that the owner chooses having heard it. Never fall back on
your own: not to `calm`, not to a neighbour emotion, not to the narrator or another voice,
and not by editing the annotation's emotions to fit the references you have.

## Approval

The owner's approval after listening is what lets `fullcast produce` start for a main voice
or the narrator, and nothing replaces it: not the checks passing, not a deadline, not "the
owner said to make it work". Never write `"approved": true` in `cast.json` yourself, and run
`fullcast cast approve` only for a voice the owner approved after hearing it. If the owner is
away, prepare everything else (references, audition, the list of what waits for them) and
stop. A changed reference (`cast add` again) withdraws its approval: the voice is heard and
approved again.

## Where the user decides

- The owner decides which characters are `main` and who is the narrator character (past the
  boundary: from numbers only, below).
- Where recordings come from, and every voice of a main character or the narrator.
- Each missing reference reported by `fullcast cast check <vol>`: a new recording, or a
  fallback in `cast.json` with the owner's agreement.
- Approval: `fullcast cast approve <voice>` only after the owner listened and said yes.

## Local page

For a readable volume, use a `voice` request per voice with its exact cast name, volume
and empty items. The Voices tab records approval itself. Check the decision and the cast,
never approve a second time. A refusal sends you back to the recordings. A refused voice shows
as refused, whatever its approval, and stops production (an `approval` need of `cast check`)
until its remark is closed: run `fullcast remarks done <id>` once the voice was changed or the
owner agreed to keep it. The owner approving it in the tab closes it too. Use `listen` for comparisons and
`choice` for explicit fallback decisions. Never request a named voice past the boundary.
Use the anonymous audition procedure below for those volumes.

With the page, follow the request procedure in `${CLAUDE_PLUGIN_ROOT}/skills/reference/setup.md`.
Right after `fullcast request new <file.json>`, run `fullcast request wait <id>` as a
background command, without `--timeout`: the harness tells you when it ends, the moment the
owner submits. Go on with work that does not depend on the answer, or end your turn saying a
request waits in the page; when told, read `fullcast request show <id> --json` before acting.
Never poll in a loop. Where no command can run in the background: `--timeout 60`, or the
owner's word.
Exit 4 from `request wait`: the page hides that request (made before `read_up_to` moved): ask in chat, then close it.
Route pending `fullcast remarks list` entries through `listening-feedback`.
Without the page, keep the same stops and ask in chat.

## Spoiler boundary

`read_up_to` in `project.toml` is the last volume the owner has read. For a later volume,
voice and character names are story: what the owner sees is numbers and paths only. `fullcast`
already shows counts there (`cast check`, `cast show`) and writes the names under
`build/private/`; read that file when you need them, never repeat them.

**New voices past the boundary.** Before an audition the tool has no anonymous name for a voice
(only `fullcast audition` gives one, and only to a voice that has a reference). So number them
yourself: in `build/private/<vol>-new-voices.md`, write each voice the volume needs that has no
reference yet, in order of first appearance, as `new-01`, `new-02`... with its real name and
its number of lines. That file is the only link between the labels the owner answered about
and the voices: the tool cannot compute it again. Keep it as long as answers about those labels
are pending, and never number the voices again after `build/` was cleaned: if the file is
gone, stop, tell the owner which labels are lost, and reconcile with them before acting on any
earlier answer. Show the owner only the labels and the number of lines of each (and how
many chapters it speaks in). Never tell them its name, its role, its relation to other
characters, or what the character does. The owner decides, from those numbers, which ones are
`main`, and gives for each a recording or a standing rule (for example: borrow an existing
voice of the cast, written as `same_as` in `cast.json`). Never set `main`, a recording or a
borrowed voice yourself; write what the owner decided with the file tools (Write or Edit of
`characters.json` and `cast.json` may show the name; that is accepted). A command line that
names the character would show it: put such a command in a file under `build/private/` and run
that file in the shell it is written for: a `.sh` file with Bash, a `.ps1` file with
PowerShell; on Windows without Bash, write a `.ps1`. For `cast add`,
use `--volume <vol>` so that its output stays private too
(`fullcast cast add <voice> <key> <audio> --volume <vol>`).

**Listening and approval.** `fullcast audition <vol>` then names the folders anonymously
(`voice-03`); note in the private file which `new-` label each became, ask for approvals by
that audition name. Keep the mapping across reruns. If lost, stop and reconcile the labels with
the owner before acting on earlier answers. Approve with
`fullcast cast approve voice-03 --audition <vol>`: the audition flag resolves the name and
records the approval where that audition's listing says it holds, the same rule as the page:
the volume's block when the volume changes the recordings of the voice, else the shared part.
`fullcast cast approve voice-03 --audition <vol> --volume <vol>` records it in that block
whatever the listing says; never use it for recordings the block does not change.

The agents' own rules are in `${CLAUDE_PLUGIN_ROOT}/skills/reference/annotation-guide.md`, section 2.
