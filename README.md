# fullcast-audiobook

Turn a novel into a full-cast audiobook: one distinct voice per character, a narrator,
and a final `.m4b` file. The command-line tool is `fullcast`.

**Status: early development.** Nothing here is stable yet; interfaces will change.

## Requirements

- An NVIDIA GPU
- Docker (speech synthesis runs in a container; the host tool never imports GPU libraries)
- Python 3.11 or newer

## Install (development)

```
uv sync
uv run fullcast --version
```

## Claude Code plugin

This repository is also a Claude Code plugin, `fullcast`: agents that summarize, annotate and
review each chapter, and skills (`new-audiobook`, `cast-voices`, `produce-volume`,
`listening-feedback`) that lead the work with the `fullcast` command. From a clone:

```
claude plugin marketplace add <path of this repository>
claude plugin install fullcast@fullcast-audiobook
```

The skills check the `fullcast` command, Docker and the engine image as
[docs/setup.md](docs/setup.md) says.

## Voices and rights

Use only voices you have the rights to, or the explicit permission of the speaker to use.
Do not clone or imitate a real person's voice without their consent. You are responsible
for the texts you process and the voices you use.

## License

Apache License 2.0. See `LICENSE` and `NOTICE`.
