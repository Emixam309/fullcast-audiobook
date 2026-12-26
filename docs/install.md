# Install

You install three things once: the command, the engine that makes the sound, and the Claude Code
plugin. Count about 15 GB of disk with the models.

## Before you start

- Windows 11 and an NVIDIA card with a recent driver. All of it was run on one RTX 4080 with
  16 GB; a smaller card was never tried.
- git 2.30 or newer, and [uv](https://docs.astral.sh/uv/), which brings its own Python.
- ffmpeg: `winget install Gyan.FFmpeg`.
- [Claude Code](https://claude.com/claude-code).

On Linux, use the [Docker image](#with-docker) instead of the Windows engine. It was never tested
there.

## 1. The command

Clone the repository, then from its folder:

```
uv tool install --reinstall .
fullcast --version
```

If the shell does not find `fullcast`, run `uv tool update-shell` and open a new shell.

## 2. The engine

```
fullcast engine install --folder D:/fullcast-engine
fullcast engine status
```

This downloads about 4 GB into that one folder. Delete the folder to remove the engine. The same
command finishes an installation cut short, and updates the engine after an update of the tool.

The speech models, about 6.7 GB, are downloaded the first time you make a sound, so that first
command takes longer.

## 3. The plugin

Still from the folder of the repository:

```
claude plugin marketplace add ./
claude plugin install fullcast@fullcast-audiobook
```

Open a new Claude Code session. You are ready for [your first book](first-book.md).

## Optional parts

| Part | What it adds | Command |
|---|---|---|
| Structure of music | verses, choruses and better loops in your tracks | `fullcast engine install --structure-model` |
| A second separator | another way to take voices out of a mix | `fullcast engine install --separator-roformer` |

Both are off because the licence of their models is unclear or missing. Read
[the models](developing/engine.md#5-the-models) before you turn one on.

## With Docker

Docker replaces the Windows engine; everything else stays the same. You need Docker with GPU
support and about 30 GB for the image. From the folder of the repository:

```
docker build -t fullcast-engine:dev docker
```

The build takes a long time, once. On Windows, `fullcast` prefers its own engine once installed;
`runtime = "docker"` in the [settings](settings.md#gpu) asks for Docker.

## If something fails

- **The packages do not load at the end of the installation.** Install the Microsoft Visual C++
  runtime (x64).
- **The card runs out of memory, or the engine stalls.** Lower `max_sequences` in the
  [settings](settings.md#engine).
- **A game or another program needs the card.** `fullcast guard on` pauses the work while it runs.

More on the engine, its models and what was never tried: [the engine in detail](developing/engine.md).
