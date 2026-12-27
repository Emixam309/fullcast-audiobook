# fullcast-audiobook

What to know before changing this repository, and that the code and the docs do not say. Keep
it short and true: correct it in the task that changes a rule or meets a trap.

## What is here

| Path | What |
|---|---|
| `src/fullcast` | the `fullcast` command (entry `fullcast.cli:main`): import, annotation, casting, generation, audit, assembly, music, m4b |
| `src/fullcast/ui` | the local page, `fullcast ui`: routes in Python, the page in `static/` |
| `src/fullcast/worker` | what runs inside the engine: synthesis, transcription, everything about music |
| `.claude-plugin/`, `skills/`, `agents/` | the Claude Code plugin; `skills/reference/` holds what its skills and agents read |
| `docker/` | the engine: the image, the pinned models, the patches, and what `fullcast engine install` reads |
| `docs/` | the guides, in English and in French (`docs/fr/`); `docs/developing/` for whoever changes the tool |
| `website/`, `tools/build_site.py` | the documentation site |
| `tools/showcase/` | the works the pictures of the guides are taken from: an invented novel, and a tale |
| `tests/` | one folder per package; `tests/fake_worker.py` stands for the engine |

The host has no runtime dependency (`dependencies = []`) and never imports torch, the speech
model or Whisper (`tests/test_host_imports.py`). Whatever touches the GPU runs in the engine: a
process on Windows, or a container.

## Rules

1. **Nothing private, and no sound.** The repository is public. No text of a book, no voice,
   recording, music or model; no path or host name of someone's machine, no e-mail. Examples
   and tests use invented works and names, but for the public-domain tale of `tools/showcase/`.
   Git ignores sound files on purpose.
   `tools/check_private_terms.py <list>` reads the tree and the whole history for the terms of
   a list kept outside the repository.
2. **The reading boundary.** A project says how far its reader has read (`read_up_to`). Past
   it, what a command prints, logs or serves holds numbers, ids, codes and project paths, never
   a name or a line of text (`src/fullcast/spoilers.py`). Anything added keeps it so.
3. **A check warns before it blocks.** What guards a decision someone made by ear says so and
   goes on; it does not stop a volume.

## Conventions

- **English** for code, comments, docs, commit messages and what commands print. The page
  speaks English and French (`src/fullcast/ui/static/strings.js`, every key in both), and so
  do the guides.
- **Words.** "The owner" is whoever makes the audiobook. A video or a recording that voices or
  music are taken from is a *media item* (`fullcast media`), whatever it is.
- **Commits.** Few: one to three per task. In English, prefixed as `git log` shows (`feat`,
  `fix`, `perf`, `test`, `docs`, `ci`), with no `Co-Authored-By` line.
- **Docs go with the code.** `tests/test_docs.py` reads the README and `docs/`; other tests
  read the skills, the agents and the CI workflow. The guides stay short: detail goes to
  `docs/developing/` and `skills/reference/`.
- **Normal use first.** Code and test what happens in real use, not improbable cases.
- **Trying by hand** is done on an invented work (`tools/showcase/make.py`, or the builders in
  `tests/`), never on a real project. No test needs the GPU.
- **Working notes**, plans and worktrees go under `.superpowers/`, which git ignores.

## Commands

```
uv sync --locked                 # refuses a stale uv.lock
uv run pytest tests/<folder>     # the folders touched
uv run ruff check .
uv run ruff format --check .
uv run --group docs python tools/build_site.py --url https://docs.example.org
```

- The whole suite has about 7,700 tests: some 8 minutes in CI, several times that on Windows.
  CI (`.github/workflows/ci.yml`) runs lint, format, the suite and the site's build at every
  push, on any branch: Python 3.11, Ubuntu and Windows on GitHub, Ubuntu alone elsewhere.
- `.github/workflows/site.yml` publishes the site with GitHub Pages when one of its files
  changes on `main`.
- The repository is SHA-256: `actions/checkout@v6` reads it; an older git and some graphical
  clients do not.

## Traps already met

- **Windows is not the CI.** A test passed on Windows and failed on Linux (a folder without
  rights reads as empty for an ordinary user; a child never reaped counts as alive where the
  first process is not an init) or on Python 3.11 (Windows' monotonic clock ticks every 16 ms
  before 3.13: compare two durations on one clock only). To reproduce Linux: a throw-away
  `python:3.12-slim` container, an ordinary user, the repository mounted read-only and cloned
  inside. To reproduce 3.11: `UV_PROJECT_ENVIRONMENT=<another folder>` and
  `uv sync --locked --python 3.11`, so that `.venv` is left alone.
- **Shell.** In an agent's shell `set -e` may not stop a script: guard each step that matters
  with `|| exit 1`. In Git Bash, `MSYS_NO_PATHCONV=1` before a `fullcast` or `docker` command,
  and `C:/…` paths for `git -C`. A program that holds the folder (a git client) makes a rename
  fail.
- **The page.** Its server keeps the static files in memory: start `fullcast ui` again to see
  a change. Its index (`build/cache/page_index.sqlite` in a project) is rebuilt once after any
  change of the tool's code, so the launch that follows is slow on a long work. Look at a
  change in a real browser.
- **Known limit, left as it is**: a folder the tool cannot list reads as an empty volume.
