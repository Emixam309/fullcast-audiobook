# Developing

For whoever changes the tool, or wants to know why it works as it does.

| Page | What it holds |
|---|---|
| [The engine in detail](engine.md) | the two ways it runs, the models, their licences, what was never tried |
| [The local page](local-page.md) | every view of `fullcast ui`, and its security |
| [Adding a language](adding-a-language.md) | what each language gets, and how to give one its rules |
| [Performance](performance.md) | what was measured, and where the time goes |
| [Steps of the engine](engine-steps.md) | changing the number of synthesis steps |

## Set up

```
uv sync
uv run fullcast --version
uv run pytest -q
```

## This site

Built from these same pages, with [Zensical](https://zensical.org/), into `build/site/public`:

```
uv run --group docs python tools/build_site.py --url https://docs.example.org
```

`--url` is the address the site will be served at. On GitHub, `.github/workflows/site.yml` builds and
publishes it, only when one of its files changes on `main`.

The pictures of the local page are taken in its dark theme, for each language (`en`, `fr`), on two
works with hums for voices: Little Red Riding-Hood, in the public domain, and an invented novel where
several volumes or music are needed (`home`, `characters`, `music`, `loop`):

```
uv run --with soundfile python tools/showcase/make.py en build/showcase/en --pictures docs/images
```

The picture shown beside a shared link (`website/en/preview.png`, `website/fr/preview.png`) is taken
from `tools/showcase/preview.html`, which says how.

A guide changed in one language is changed in the other: a test compares them.

## The reference of the skills

The plugin's skills and agents read their own pages, in `skills/reference/`. They are long and exact:
file formats, checks, casting, production, media, music, the vault. Look there when a guide is not
precise enough.

- [Setup](../../skills/reference/setup.md)
- [File formats](../../skills/reference/formats.md)
- [Annotation guide](../../skills/reference/annotation-guide.md)
- [Checks](../../skills/reference/checks.md)
- [Casting](../../skills/reference/casting.md)
- [Production](../../skills/reference/produce.md)
- [Media](../../skills/reference/media.md)
- [Music](../../skills/reference/music.md) and the [music guide](../../skills/reference/music-guide.md)
- [Vault](../../skills/reference/vault.md)
