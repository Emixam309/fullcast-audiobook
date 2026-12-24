# fullcast-audiobook: notes for Claude

Read at the start of every session in this repository. It holds what the code and the docs do
not say: how the owner wants the work done, the rules that never bend, and the traps already
met. Keep it short and true: when a rule changes or a trap is found, correct this file in the
same task.

## Talking with the owner

- The owner writes in French: answer in French, with its accents, plainly and briefly. The
  repository is in English (code, comments, docs, commit messages, what commands print); only
  the texts of the local page are French (`src/fullcast/ui/static/strings.js`).
- Say what was run and what it gave. Never an invented time or figure: read the clock, read the
  output. Before a batch that lasts, say what it is and how long it should take.
- Ask only what is really the owner's to decide. What the tool, this file or an earlier answer
  already settles is not asked again. One question at a time, alone at the end of the message.
- A report gives the result first, then what differs from what was announced, mistakes included.

## What this repository is

- `fullcast`, a command (`src/fullcast`, entry `fullcast.cli:main`) that turns a novel into a
  full-cast audiobook: import, annotation, casting, generation, audit, assembly, music, m4b.
- A local page, `fullcast ui` (`src/fullcast/ui`, static files in `ui/static`).
- A Claude Code plugin, at the root: `.claude-plugin/`, `skills/`, `agents/`.
- The engine image (`docker/`). The host has no runtime dependency (`dependencies = []`):
  synthesis, transcription and everything about music run in the worker
  (`src/fullcast/worker`), inside the container. The package folder is mounted there read-only,
  so a change of the worker is live at the next session; a change of the image needs a rebuild,
  which is asked first.
- The docs are in `docs/`; the README's "Documentation" table says what each page holds.
- The owner's own audiobook is another folder, with its own CLAUDE.md and its journal. This
  repository holds the tool only.

## Rules that never bend

1. **Nothing private here.** The repository is public. No text of a book, no voice, recording,
   music, model, example or demo; no path of the owner's machine, no host name, no name of a
   work or of a character, no author name, e-mail or hosting URL written into a file. Before a
   push, `tools/check_private_terms.py --skip-identity <list>` must find nothing; the list is
   kept outside the repository and is never opened, copied or quoted: only its count is read.
2. **The reading boundary.** A project says how far its owner has read (`read_up_to`). What a
   command prints holds numbers, ids, codes and project paths, never the text of what lies past
   the boundary; keep it so in anything added. In a session, nothing of the owner's project
   past the boundary is displayed or quoted, by Claude or by an agent it starts.
3. **Push only when the owner asks**, each time; never a forced push. Two remotes: `origin`
   (GitHub, public) and `gitea` (the owner's own server). Nothing goes to PyPI.
4. **The owner's project is not a test bench.** No take generated again, no `build/` cleaned,
   no long job on the GPU or the processor without the owner's word; one GPU job at a time,
   through the guard. To measure the page on it: GET only, on a port of one's own, the server
   stopped afterwards.
5. **Hands off the machine.** Not the owner's Claude configuration, nor the plugin's
   installation, nor the guard's switch, nor a container or program not started in the session.

## How to build here

- **Port first.** The tool must do everything the owner's earlier private project did, in a
  generic form where that is possible. French first, English next; no effort on other
  languages until asked.
- **Normal use, not improbable cases.** Code and test what happens in real use. One review per
  task; a round of fixes only for a broken function or a leak of the reading boundary. A plan
  counted in tens of hours is the sign of a scope to cut, and is cut before it is shown.
- **A check warns before it blocks.** What protects a listening decision of the owner says so
  and goes on; it does not stop a volume. One transition that no longer sounded as heard once
  stopped three books: it is now a warning, played as it is. A decision imported from the
  earlier project counts as kept; the owner is not asked to hear it again.
- **Few commits**: one to three per task, in English, prefixed as `git log` shows (`feat`,
  `fix`, `perf`, `test`, `docs`, `ci`), with the `Co-Authored-By` line of the model that wrote
  the code. The identity is the one configured in this repository.
- **Plans and specs** only when the owner asks or when the work spans sessions; a plan lists
  steps, files and what done looks like, without the code. Working notes, briefs and worktrees
  go under `.superpowers/` (ignored by git). Several chains at once: one driver agent per
  chain, which reports at the end.
- **The local page.** Nothing the owner listens or decides with is folded away or removed
  without asking (player, splice instants on the bar, counters in the section heads, volume,
  collapsible sections, sticky heads). Real names of tracks. Every change is looked at in a
  real browser, and measured on a project of two dozen volumes. A new look is shown as a
  mock-up before it is coded. After a change, remind the owner to start `fullcast ui` again.

## Commands

```
uv sync --locked            # refuses a stale uv.lock
uv run pytest               # about 20 min here, 7,000 tests: the folders touched first
uv run ruff check .
uv run ruff format --check .
```

- The whole suite, lint and format pass before a push; a doc changed goes with the code
  (`tests/test_docs.py` reads the README and `docs/`).
- CI (`.github/workflows/ci.yml`): on GitHub, Ubuntu and Windows with Python 3.11 and 3.12;
  on any other server one job (Ubuntu, 3.11), because jobs started together on one runner
  broke each other's copy of an action and a Windows runner may not exist.
- The repository is SHA-256: `actions/checkout@v6` reads it, older versions and some graphical
  git clients do not.

## Traps already met

- **Windows is not the CI.** A test passed here and failed on Linux (a folder without rights
  reads as empty for an ordinary user; a child never reaped counts as alive where the first
  process is not an init) or on Python 3.11 (Windows' monotonic clock ticks every 16 ms before
  3.13: two durations are compared on one clock only). To reproduce Linux: a throw-away
  `python:3.12-slim` container, an ordinary user, the repository mounted read-only and cloned
  inside. To reproduce 3.11: `UV_PROJECT_ENVIRONMENT=<another folder>` and
  `uv sync --locked --python 3.11`, so that `.venv` is left alone.
- **The agent's shell.** `set -e` does not stop a script there: guard each step that matters
  with `|| exit 1`. In Git Bash, `MSYS_NO_PATHCONV=1` before a `fullcast` or `docker` command,
  and `C:/…` paths for `git -C`. A program that holds the folder (a git client) makes a rename
  fail: close it first.
- **Known limit, left as it is**: a folder the tool cannot list reads as an empty volume.

## Where things are

| Path | What |
|---|---|
| `src/fullcast/text`, `annotation`, `review` | import of a book, chapters, lexicon; who speaks each line; requests to the owner and their answers |
| `src/fullcast/casting`, `scout`, `media` | voices and their reference recordings; choosing clips; dubbed episodes as a source |
| `src/fullcast/engine`, `worker`, `session.py`, `container.py` | generation and the take cache; the process in the container; the session that talks to it |
| `src/fullcast/quality`, `assembly` | audit of the takes, voice drift; chapters and the m4b |
| `src/fullcast/music` | library, sheets, transitions heard and kept, plans, mixes |
| `src/fullcast/vault` | the vault of a story, dated by chapter |
| `src/fullcast/produce*.py`, `gpu*.py`, `machine.py` | the chain of a volume, the GPU guard, the machine's settings |
| `src/fullcast/ui` | the local page: routes in Python, the page in `static/` |
| `tests/` | one folder per package; `tests/fake_worker.py` stands for the container |

## Open work (2026-12-24)

- The local page, asked by the owner in three steps: speed, states that tell the truth, then
  look and use. The first two are started on the local branch `feat/page-truth-speed` (its
  brief and ledger under `.superpowers/sdd/2026-12-24-page-truth-speed/`): one request for all
  volumes is done; the slow routes were under correction when the work was stopped; the rest is
  not begun. Nothing of it is merged. The look waits for a mock-up.
- `astral-sh/setup-uv@v5` runs on a Node version GitHub declares deprecated.
