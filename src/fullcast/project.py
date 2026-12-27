"""A work's folder: ``project.toml`` loading, validation and creation (``fullcast new``)."""

from __future__ import annotations

import argparse
import dataclasses
import difflib
import json
import os
import re
import string
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Any
from urllib.parse import urlsplit

from fullcast import spoilers
from fullcast.casting.similar import SIMILAR
from fullcast.languages.registry import LANGUAGES, describe_languages, says_numbers
from fullcast.quality.forced import PLAUSIBLE_WORD
from fullcast.quality.suspicion import SUSPECTS
from fullcast.spoilers import FullcastError
from fullcast.text.lexicon import LEXICON_FILE
from fullcast.text.lexicon import STARTER as LEXICON_STARTER

CONFIG_NAME = "project.toml"
_VOLUME_NAME_RE = re.compile(r"vol\d+")
_OUTPUT_FIELDS = ("title", "vol", "number")  # the placeholders of [project] output_name


class ConfigError(FullcastError):
    """A problem in project.toml or in the arguments that create one. Never about story text."""

    def __init__(self, text: str) -> None:
        super().__init__(text.replace("{", "{{").replace("}", "}}"))


@dataclass(frozen=True)
class EngineSettings:
    steps: int = 10
    narrator_steps: int = 16
    tense_steps: int = 25
    narrator_tense_steps: int = 25
    cfg: float = 2.0
    seeds: tuple[int, ...] = (42, 7, 3)
    fallback_seeds: tuple[int, ...] = (11, 23, 57)
    max_sequences: int = 6
    # Chapters read line by line, one take per segment (an opening, credits): never merged.
    unmerged_chapters: tuple[str, ...] = ()
    # The voice drift check embeds the 1.2 s windows of a take in one batch: a little faster,
    # its distances move a little (up to 3.5e-4 measured), so off by default.
    batch_voice_windows: bool = False
    # Takes made of each spelling by ``fullcast lexicon try`` (two, as in the bench it ports).
    respelling_takes: int = 2
    # A word Whisper writes otherwise is not counted against a take when Whisper, given the
    # expected text, finds it at least this probable (``quality.forced``).
    plausible_word: float = PLAUSIBLE_WORD
    # ``fullcast audit`` lists this many of the volume's most suspect takes by sound to listen
    # to (``quality.suspicion``); 0: none.
    suspects: int = SUSPECTS
    # ``fullcast cast check --similar`` warns of two voices whose centres have a cosine
    # similarity over this (``casting.similar``).
    similar_voices: float = SIMILAR


DEFAULT_IMAGE = "fullcast-engine:dev"
DEFAULT_MODEL_VOLUME = "fullcast-models"
# ``[gpu] runtime``: where the engine runs (``fullcast.native.default_launcher``)
RUNTIMES = ("auto", "native", "docker")


@dataclass(frozen=True)
class GpuSettings:
    lock_file: Path | None = None
    queue_dir: Path | None = None
    # superseded by the machine's GPU guard (fullcast.gpu_activity), still read: while its
    # switch was never set, pause_for_games turns it on; games count as busy while they run
    pause_for_games: bool = False
    games: tuple[str, ...] = ()
    # auto: the Windows engine on Windows once it is installed, else Docker
    runtime: str = "auto"
    image: str = DEFAULT_IMAGE  # Docker only
    # A host folder for the model cache; None: the models folder of the Windows engine, or with
    # Docker the named volume DEFAULT_MODEL_VOLUME.
    model_cache: Path | None = None


def find_root(start: Path) -> Path | None:
    """The folder of the work ``start`` is in: itself or a parent, with a ``project.toml``."""
    return next((f for f in (start, *start.parents) if (f / CONFIG_NAME).is_file()), None)


@dataclass(frozen=True)
class Project:
    """A loaded work. Paths are absolute here and relative in the files on disk."""

    root: Path
    title: str
    language: str
    author: str = ""
    read_up_to: str | None = None
    output_dir: Path | None = None
    # the library copy's path under output_dir, with placeholders; None: "<title> - <vol>.m4b",
    # or "<title>.m4b" for a work shown as one book (``one_book``)
    output_name: str | None = None
    engine: EngineSettings = field(default_factory=EngineSettings)
    gpu: GpuSettings = field(default_factory=GpuSettings)
    # [text] numbers = "spoken": numbers sent to the voice in words (``languages``)
    spoken_numbers: bool = False
    volume_overrides: Mapping[int, Mapping[str, Any]] = field(default_factory=dict)
    # the address of the owner's Audiobookshelf ([audiobookshelf] url), without a final slash
    audiobookshelf_url: str | None = None
    # a folder of music without a book (``fullcast music init --alone``): no volume, no
    # reading boundary, and a language only if one was written (else "")
    music_only: bool = False
    # a work made of one book: see ``one_book``, which everything reads instead
    single_volume: bool = False

    # -- loading ---------------------------------------------------------------------------

    @classmethod
    def load(cls, path: str | os.PathLike[str], *, adding: str | None = None) -> Project:
        """Load the project in folder ``path`` (or from its ``project.toml``). ``adding``: a
        volume about to be imported, which an ``[engine.volumes]`` block may already name."""
        target = Path(path).resolve()
        config = target if target.is_file() else target / CONFIG_NAME
        return _parse(config.parent, config, adding)

    @classmethod
    def find(
        cls, start: str | os.PathLike[str] | None = None, *, adding: str | None = None
    ) -> Project:
        """Load the project containing ``start`` (default: the current folder), walking up."""
        here = Path(start if start is not None else Path.cwd()).resolve()
        folder = find_root(here)
        if folder is None:
            raise ConfigError(f"no {CONFIG_NAME} in {here} or any parent folder")
        return cls.load(folder, adding=adding)

    # -- derived paths ---------------------------------------------------------------------

    @property
    def config_path(self) -> Path:
        return self.root / CONFIG_NAME

    @property
    def build_dir(self) -> Path:
        return self.root / "build"

    @property
    def private_dir(self) -> Path:
        return self.build_dir / "private"

    @property
    def events_path(self) -> Path:
        return self.build_dir / "events.jsonl"

    @property
    def status_path(self) -> Path:
        return self.build_dir / "status.json"

    @property
    def control_path(self) -> Path:
        return self.build_dir / "control.json"

    @property
    def text_dir(self) -> Path:
        return self.root / "text"

    @property
    def annotations_dir(self) -> Path:
        return self.root / "annotations"

    # -- queries ---------------------------------------------------------------------------

    def volume_settings(self, volume: str) -> EngineSettings:
        """Common engine settings, then the exceptions declared for ``volume``."""
        if not _VOLUME_NAME_RE.fullmatch(volume):
            raise ConfigError(f"invalid volume name {volume!r}: expected 'vol' and a number")
        return dataclasses.replace(
            self.engine, **self.volume_overrides.get(spoilers.volume_number(volume), {})
        )

    def is_restricted(self, volume: str) -> bool:
        return spoilers.is_restricted(self.read_up_to, volume)

    def volumes(self) -> list[str]:
        """Volumes that have a text or annotations folder, in numeric order."""
        names: set[str] = set()
        for base in (self.text_dir, self.annotations_dir):
            if base.is_dir():
                names.update(
                    p.name
                    for p in base.iterdir()
                    if p.is_dir() and _VOLUME_NAME_RE.fullmatch(p.name)
                )
        return sorted(names, key=lambda n: spoilers.volume_number(n) or 0)

    @property
    def one_book(self) -> bool:
        """Whether a person is shown one book, never "volume 1": ``single_volume`` is set, and
        the work has no second volume (it is a series from then on, whatever the setting)."""
        return self.single_volume and len(self.volumes()) < 2


# -- validation ----------------------------------------------------------------------------


def _short(value: object) -> str:
    text = repr(value)
    return text if len(text) <= 60 else text[:57] + "..."


class _Reader:
    """Validation helpers that all report ``file: field: expected X, got Y``."""

    def __init__(self, config: Path) -> None:
        self.config = config

    def fail(self, where: str, problem: str) -> ConfigError:
        return ConfigError(f"{self.config}: {where}: {problem}")

    def table(self, value: object, where: str) -> dict[str, Any]:
        if not isinstance(value, dict):
            raise self.fail(where, f"expected a table, got {_short(value)}")
        return value

    def check_keys(self, table: Mapping[str, Any], allowed: tuple[str, ...], where: str) -> None:
        for key in table:
            if key not in allowed:
                close = difflib.get_close_matches(key, allowed, n=1, cutoff=0.6)
                hint = f" (did you mean '{close[0]}'?)" if close else ""
                raise self.fail(where, f"unknown key '{key}'{hint}; allowed: {', '.join(allowed)}")

    def string(
        self,
        table: Mapping[str, Any],
        key: str,
        where: str,
        *,
        required: bool = False,
        allow_empty: bool = False,
    ) -> str | None:
        if key not in table:
            if required:
                raise self.fail(where, f"missing required key '{key}'")
            return None
        value = table[key]
        if not isinstance(value, str) or not (allow_empty or value.strip()):
            raise self.fail(f"{where} {key}", f"expected a non-empty string, got {_short(value)}")
        return value

    def integer(self, value: object, where: str, minimum: int) -> int:
        if isinstance(value, bool) or not isinstance(value, int) or value < minimum:
            raise self.fail(where, f"expected an integer >= {minimum}, got {_short(value)}")
        return value

    def number(self, value: object, where: str) -> float:
        if isinstance(value, bool) or not isinstance(value, int | float) or value <= 0:
            raise self.fail(where, f"expected a number > 0, got {_short(value)}")
        return float(value)

    def seeds(self, value: object, where: str) -> tuple[int, ...]:
        if not isinstance(value, list) or not value:
            raise self.fail(where, f"expected a non-empty list of integers, got {_short(value)}")
        return tuple(self.integer(item, where, 0) for item in value)

    def chapters(self, value: object, where: str) -> tuple[str, ...]:
        if not isinstance(value, list) or not all(
            isinstance(item, str) and item.isdigit() for item in value
        ):
            raise self.fail(where, f"expected a list of chapter numbers, got {_short(value)}")
        return tuple(value)

    def output_name(self, table: Mapping[str, Any], where: str) -> str | None:
        """The pattern of the library copy: a relative ``.m4b`` path with known placeholders."""
        text = self.string(table, "output_name", where)
        if text is None:
            return None
        spot = f"{where} output_name"
        allowed = ", ".join(f"{{{name}}}" for name in _OUTPUT_FIELDS)
        try:
            names = [name for _, name, _, _ in string.Formatter().parse(text) if name is not None]
            if any(name not in _OUTPUT_FIELDS for name in names):
                raise self.fail(spot, f"expected only {allowed}, got {_short(text)}")
            sample = PureWindowsPath(text.format(title="title", vol="vol01", number=1))
        except (ValueError, KeyError, IndexError) as exc:
            raise self.fail(spot, f"not a valid pattern ({exc}): {_short(text)}") from None
        if sample.anchor or ".." in sample.parts or not text.endswith(".m4b"):
            raise self.fail(
                spot,
                f"expected a relative path under output_dir ending in .m4b, got {_short(text)}",
            )
        return text

    def web_address(self, table: Mapping[str, Any], key: str, where: str) -> str | None:
        """An http or https address, a path allowed, without its final slash. What was written
        is never repeated in a refusal: it may hold a password."""
        text = self.string(table, key, where)
        if text is None:
            return None
        try:
            parts = urlsplit(text)
            _ = parts.port  # raises when it is not a number
        except ValueError:
            parts = None
        if parts is not None and "@" in parts.netloc:
            raise self.fail(f"{where} {key}", "expected an address without a user or a password")
        if (parts is None or parts.scheme not in ("http", "https") or not parts.hostname
                or parts.query or parts.fragment or not re.fullmatch(r"[!-~]+", text)):  # fmt: skip
            raise self.fail(
                f"{where} {key}",
                'expected an address such as "https://abs.example.org" or '
                '"https://example.org/audiobookshelf"',
            )
        return text.rstrip("/")

    def engine_values(self, table: Mapping[str, Any], where: str) -> dict[str, Any]:
        """Validate the engine keys present in ``table`` (common block or one volume's)."""
        out: dict[str, Any] = {}
        for key, value in table.items():
            if key == "volumes":
                continue
            spot = f"{where} {key}"
            if key in (
                "steps",
                "narrator_steps",
                "tense_steps",
                "narrator_tense_steps",
                "max_sequences",
                "respelling_takes",
            ):
                out[key] = self.integer(value, spot, 1)
            elif key == "suspects":
                out[key] = self.integer(value, spot, 0)
            elif key in ("cfg", "plausible_word", "similar_voices"):
                out[key] = self.number(value, spot)
            elif key == "unmerged_chapters":
                out[key] = self.chapters(value, spot)
            elif key == "batch_voice_windows":
                if not isinstance(value, bool):
                    raise self.fail(spot, f"expected true or false, got {_short(value)}")
                out[key] = value
            else:
                out[key] = self.seeds(value, spot)
        return out

    def path(self, root: Path, table: Mapping[str, Any], key: str, where: str) -> Path | None:
        text = self.string(table, key, where)
        if text is None:
            return None
        if text.startswith("~"):
            raise self.fail(where + " " + key, "use an absolute path instead of ~")
        if PurePosixPath(text).is_absolute() or PureWindowsPath(text).is_absolute():
            return Path(text)
        return Path(os.path.normpath(root / text))


_ENGINE_KEYS = tuple(f.name for f in dataclasses.fields(EngineSettings))


def _parse(root: Path, config: Path, adding: str | None = None) -> Project:
    reader = _Reader(config)
    try:
        raw = tomllib.loads(config.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise ConfigError(
            f"{config}: file not found (expected {CONFIG_NAME} in the project folder)"
        ) from None
    except (tomllib.TOMLDecodeError, UnicodeDecodeError) as exc:
        raise ConfigError(f"{config}: not valid TOML: {exc}") from None
    reader.check_keys(raw, ("project", "text", "engine", "gpu", "audiobookshelf"), "top level")
    if "project" not in raw:
        raise reader.fail("top level", "missing required table [project]")

    meta = reader.table(raw["project"], "[project]")
    keys = ("title", "author", "language", "read_up_to", "output_dir", "output_name",
            "music_only", "single_volume")  # fmt: skip
    reader.check_keys(meta, keys, "[project]")
    title = reader.string(meta, "title", "[project]", required=True)
    music_only = meta.get("music_only", False)
    if not isinstance(music_only, bool):
        raise reader.fail(
            "[project] music_only", f"expected true or false, got {_short(music_only)}"
        )
    single_volume = meta.get("single_volume", False)
    if not isinstance(single_volume, bool):
        raise reader.fail(
            "[project] single_volume", f"expected true or false, got {_short(single_volume)}"
        )
    language = reader.string(meta, "language", "[project]", required=not music_only) or ""
    if language not in LANGUAGES and not (music_only and "language" not in meta):
        raise reader.fail(
            "[project] language",
            f"expected one of: {describe_languages()}; got {_short(language)}",
        )
    author = reader.string(meta, "author", "[project]", allow_empty=True) or ""
    read_up_to = reader.string(meta, "read_up_to", "[project]")
    if read_up_to is not None and not _VOLUME_NAME_RE.fullmatch(read_up_to):
        raise reader.fail(
            "[project] read_up_to",
            f"expected a volume name like 'vol03', got {_short(read_up_to)}",
        )
    if music_only and read_up_to is not None:
        raise reader.fail(
            "[project] read_up_to", "a folder of music only has no volume: remove this line"
        )
    output_dir = reader.path(root, meta, "output_dir", "[project]")
    output_name = reader.output_name(meta, "[project]")

    text_table = reader.table(raw.get("text", {}), "[text]")
    reader.check_keys(text_table, ("numbers",), "[text]")
    if text_table.get("numbers", "spoken") != "spoken":
        raise reader.fail(
            "[text] numbers",
            f"expected 'spoken' (or no such line), got {_short(text_table['numbers'])}",
        )

    engine_table = reader.table(raw.get("engine", {}), "[engine]")
    reader.check_keys(engine_table, (*_ENGINE_KEYS, "volumes"), "[engine]")
    engine = EngineSettings(**reader.engine_values(engine_table, "[engine]"))

    # by volume number, as cast.json and read_up_to match volumes: "vol2" is vol02
    overrides: dict[int, dict[str, Any]] = {}
    blocks: dict[int, str] = {}
    volumes = reader.table(engine_table.get("volumes", {}), "[engine.volumes]")
    for name, block in volumes.items():
        where = f'[engine.volumes."{name}"]'
        number = spoilers.volume_number(name) if _VOLUME_NAME_RE.fullmatch(name) else None
        if number is None:
            raise reader.fail(where, "expected a volume name like 'vol03'")
        table = reader.table(block, where)
        reader.check_keys(table, _ENGINE_KEYS, where)
        if number in overrides:
            raise reader.fail(
                where, f'the same volume as [engine.volumes."{blocks[number]}"]: keep one block'
            )
        overrides[number] = reader.engine_values(table, where)
        blocks[number] = name

    gpu_table = reader.table(raw.get("gpu", {}), "[gpu]")
    reader.check_keys(
        gpu_table,
        ("lock_file", "queue_dir", "pause_for_games", "games", "runtime", "image", "model_cache"),
        "[gpu]",
    )
    runtime = gpu_table.get("runtime", RUNTIMES[0])
    if runtime not in RUNTIMES:
        raise reader.fail(
            "[gpu] runtime", f"expected one of {', '.join(RUNTIMES)}, got {_short(runtime)}"
        )
    pause = gpu_table.get("pause_for_games", False)
    if not isinstance(pause, bool):
        raise reader.fail("[gpu] pause_for_games", f"expected true or false, got {_short(pause)}")
    games = gpu_table.get("games", [])
    if not isinstance(games, list) or not all(isinstance(g, str) and g for g in games):
        raise reader.fail("[gpu] games", f"expected a list of program names, got {_short(games)}")
    gpu = GpuSettings(
        lock_file=reader.path(root, gpu_table, "lock_file", "[gpu]"),
        queue_dir=reader.path(root, gpu_table, "queue_dir", "[gpu]"),
        pause_for_games=pause,
        games=tuple(games),
        runtime=runtime,
        image=reader.string(gpu_table, "image", "[gpu]") or DEFAULT_IMAGE,
        model_cache=reader.path(root, gpu_table, "model_cache", "[gpu]"),
    )
    shelf = reader.table(raw.get("audiobookshelf", {}), "[audiobookshelf]")
    reader.check_keys(shelf, ("url",), "[audiobookshelf]")
    project = Project(
        root=root,
        title=title,
        language=language,
        author=author,
        read_up_to=read_up_to,
        output_dir=output_dir,
        output_name=output_name,
        engine=engine,
        gpu=gpu,
        spoken_numbers="numbers" in text_table,
        volume_overrides=overrides,
        audiobookshelf_url=reader.web_address(shelf, "url", "[audiobookshelf]"),
        music_only=music_only,
        single_volume=single_volume,
    )
    if overrides:
        known = {spoilers.volume_number(v) for v in [*project.volumes(), adding or ""]}
        for number, name in blocks.items():
            if number not in known:
                raise reader.fail(
                    f'[engine.volumes."{name}"]',
                    f"no such volume (no folder text/vol{number:02d} or "
                    f"annotations/vol{number:02d}); import the volume first, or correct the name",
                )
    return project


# -- creation ------------------------------------------------------------------------------

_TEMPLATE = """\
# fullcast project file. Paths are relative to this folder unless absolute.
# Unknown keys are an error, so a typo cannot silently cost a night of GPU time.
# Every key and its default: docs/settings.md.

[project]
title = {title}
author = {author}
# One language per work. Run `fullcast new --help` or see the docs for the supported codes.
language = {language}
# Last volume you have read. Everything after it shows only numbers and file paths on
# screen and in logs; details go to build/private/. Without it, nothing is restricted.
# read_up_to = "vol03"
# A single book, not a series: the local page and the finished book then name no volume. Commands
# and folders still say vol01. A second volume makes the work a series again.
{single_volume}
# Copy each finished volume here (an existing file is archived, never overwritten).
# output_dir = "../library"
# The copy's path under output_dir, with {{title}}, {{vol}} and {{number}} (the volume's number).
# output_name = "Volume {{number:02d}}/{{title}} - Volume {{number:02d}}.m4b"

[text]
# Numbers, hours, measures and numerals (XIV) sent to the voice in words ("15 h 30" as "quinze
# heures trente"). French only: no effect in another language. Without this line they are sent
# as written. Adding or removing it makes again the takes of the lines that hold one.
{numbers}

[engine]
# Diffusion steps: plain text, narrator, and tense or intense passages (characters' anger,
# tension and fear, and short exclamations; the narrator's tension reference).
# steps = 10
# narrator_steps = 16
# tense_steps = 25
# narrator_tense_steps = 25
# Guidance strength.
# cfg = 2.0
# Seeds tried for each line, then the fallback seeds if all of them fall under the threshold.
# seeds = [42, 7, 3]
# fallback_seeds = [11, 23, 57]
# Lines synthesised at once. Lower it if the engine stalls.
# max_sequences = 6
# Chapters read line by line, never merging neighbours of one voice: an opening or credits,
# for example ["00", "99"].
# unmerged_chapters = []
# The voice check embeds the short windows of each take in one batch: a little faster on the
# GPU, but its distances move slightly (no refusal changed on the takes measured).
# batch_voice_windows = false
# Takes of each spelling made by `fullcast lexicon try` to hear a respelling.
# respelling_takes = 2
# A word Whisper writes otherwise (a homophone, an agreement, a name) does not count against a
# take when Whisper, given the expected text, finds it at least this probable from the sound.
# plausible_word = 0.005
# fullcast audit lists this many of the volume's takes that sound the most suspect (a voice
# drifting, dragging, hissing, a low score), to listen to; 0 lists none.
# suspects = 20
# fullcast cast check --similar warns of two voices whose timbres are more similar than this
# (1: the same voice); raise it if it names voices you tell apart by ear.
# similar_voices = 0.7

# Exceptions for one volume; any [engine] key may be repeated here.
#   [engine.volumes."vol02"]
#   steps = 16

[gpu]
# Only one GPU job runs at a time on the machine. By default the lock file and its queue of
# waiting jobs are per user and shared by all projects; point these at the files of another
# tool that must not use the GPU at the same time.
# lock_file = "gpu.lock"
# queue_dir = "gpu.lock.queue"
# Pausing while a game uses the GPU is the machine's GPU guard, for every project of this
# user: fullcast guard on|off|status|watch.
# Where the engine runs: "auto" is the Windows engine on Windows once installed (fullcast
# engine install), else Docker; "native" or "docker" ask for one of them.
# runtime = "auto"
# Docker's engine image, and a folder for downloaded models (by default the Windows engine's
# own, or a Docker volume; do not share one folder between the two).
# image = "fullcast-engine:dev"
# model_cache = "../models"

# Your Audiobookshelf server, whose bookmarks `fullcast remarks bookmarks` turns into remarks.
# Its token is never written here: it is read from the variable AUDIOBOOKSHELF_TOKEN.
#   [audiobookshelf]
#   url = "https://abs.example.org"
"""

_GITIGNORE = """\
# Keep this repository private. text/ and annotations/ contain the book.
# Everything under build/ can be recomputed. Keep retakes/ (retakes asked after listening).
build/
# Voice references, source books and covers (covers/<vol>.jpg, put in each volume's m4b) are
# yours; keep them out of any public repository.
voices/
source/
covers/
"""

_DECISIONS = """\
# Decisions

Choices that are settled. Agents read this file and never ask these questions again.
Add one line per decision, with the date.
"""

_LISTENING = """\
# Listening notes

Rules learned from listening, one per line. A rule for this work goes here; a rule that
holds for a whole language or for the engine should become a change to the repository.
"""

# JSON has no comments: cast.json starts empty, and skills/reference/casting.md explains it.
_CAST = """\
{
  "voices": {},
  "volumes": {}
}
"""

_NUANCES = """\
# Annotated nuance -> reference key to try before the family (skills/reference/casting.md).
# One line per nuance: the nuance, a tab, the key. For example:
# quiet grief\tgrave
"""


def _toml_string(value: str) -> str:
    return json.dumps(value, ensure_ascii=False)


def write_new_project(
    root: str | os.PathLike[str],
    *,
    title: str,
    language: str,
    author: str = "",
    single_volume: bool = False,
) -> Path:
    """Create the folder layout of a new work. Refuses a non-empty existing folder."""
    folder = Path(root)
    if language not in LANGUAGES:
        raise ConfigError(
            f"language {_short(language)} is not supported; expected one of: {describe_languages()}"
        )
    if not title.strip():
        raise ConfigError("title must not be empty")
    if folder.exists() and (not folder.is_dir() or any(folder.iterdir())):
        raise ConfigError(f"{folder} exists and is not empty; choose a new or empty folder")
    folder.mkdir(parents=True, exist_ok=True)
    (folder / CONFIG_NAME).write_text(
        _TEMPLATE.format(
            title=_toml_string(title.strip()),
            author=_toml_string(author.strip()),
            language=_toml_string(language),
            single_volume=("" if single_volume else "# ") + "single_volume = true",
            numbers=("" if says_numbers(language) else "# ") + 'numbers = "spoken"',
        ),
        encoding="utf-8",
    )
    (folder / ".gitignore").write_text(_GITIGNORE, encoding="utf-8")
    (folder / "decisions.md").write_text(_DECISIONS, encoding="utf-8")
    (folder / "listening.md").write_text(_LISTENING, encoding="utf-8")
    (folder / "cast.json").write_text(_CAST, encoding="utf-8")
    (folder / "nuances.tsv").write_text(_NUANCES, encoding="utf-8")
    (folder / LEXICON_FILE).write_text(LEXICON_STARTER, encoding="utf-8")
    for name in ("text", "annotations", "voices", "source"):
        (folder / name).mkdir()
    for name in ("text", "annotations"):
        (folder / name / ".gitkeep").write_text("", encoding="utf-8")
    return folder


_MUSIC_TEMPLATE = """\
# fullcast project file of a folder that holds music only, without a book (docs/music.md).

[project]
title = {title}
music_only = true
"""


def write_music_project(root: str | os.PathLike[str]) -> Path:
    """Make folder ``root`` (it may exist, with files) a work that holds music only, named
    after the folder. Refused inside a work: its music has its place there. A new
    ``build/`` leaves itself out of git: the folder may belong to a repository of something else."""
    folder = Path(root).resolve()
    above = find_root(folder)
    if above is not None:
        raise ConfigError(f"{folder} is already in a work ({above / CONFIG_NAME}): "
                          "run fullcast music init there, without --alone")  # fmt: skip
    if folder.exists() and not folder.is_dir():
        raise ConfigError(f"{folder} is not a folder")
    folder.mkdir(parents=True, exist_ok=True)
    build = folder / "build"
    if not build.exists():  # else what is in it is not ours to hide from git
        build.mkdir()
        (build / ".gitignore").write_text("*\n", encoding="utf-8")
    (folder / CONFIG_NAME).write_text(
        _MUSIC_TEMPLATE.format(title=_toml_string(folder.name or "Music")), encoding="utf-8"
    )
    return folder


# -- command -------------------------------------------------------------------------------


def _run_new(args: argparse.Namespace) -> int:
    folder = write_new_project(
        args.folder,
        title=args.title,
        language=args.language,
        author=args.author,
        single_volume=args.single_volume,
    )
    print(f"Created {folder / CONFIG_NAME}")
    print("Next: put the source book in source/, then edit project.toml if needed.")
    return 0


def register(subparsers: Any) -> None:
    """Register ``fullcast new``."""
    parser = subparsers.add_parser("new", help="create the folder of a new work")
    parser.add_argument("folder", help="folder to create (must not exist or be empty)")
    parser.add_argument("--title", required=True)
    parser.add_argument(
        "--language",
        required=True,
        help="language code, one of: " + ", ".join(sorted(LANGUAGES)),
    )
    parser.add_argument("--author", default="")
    parser.add_argument(
        "--single-volume",
        action="store_true",
        help="the work is one book, not a series: the page and the finished book name no volume",
    )
    parser.set_defaults(handler=_run_new)
