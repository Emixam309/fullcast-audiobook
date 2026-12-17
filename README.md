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

## Voices and rights

Use only voices you have the rights to, or the explicit permission of the speaker to use.
Do not clone or imitate a real person's voice without their consent. You are responsible
for the texts you process and the voices you use.

## License

Apache License 2.0. See `LICENSE` and `NOTICE`.
