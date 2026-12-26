"""``media/media.toml``: the sources (dubbed media items, audiobooks), and every setting of the
media work.

The settings dataclasses below are the only place where a threshold or a provisional value of
the media work is written: each field is a key of the table of the same name in
``media.toml``, and ``skills/reference/media.md`` lists them all (``provisional_values``).

Unknown keys are refused at every level, every problem is named at once, and the file is
written atomically. No file name of a media item is ever kept here: a media item is known by its
fingerprint.
"""

from __future__ import annotations

import dataclasses
import json
import math
import os
import re
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import TYPE_CHECKING, Any

from fullcast.media.errors import MediaError
from fullcast.media.paths import media_dir
from fullcast.spoilers import atomic_write_text

if TYPE_CHECKING:
    from fullcast.project import Project

FORMAT = 1
CONFIG_NAME = "media.toml"

_NAME_RE = re.compile(r"[a-z0-9][a-z0-9-]{0,23}")
_CODE_RE = re.compile(r"[a-z0-9]{1,12}")
_VOLUME_RE = re.compile(r"vol\d+")
_CLIP_RE = re.compile(r"([a-z0-9][a-z0-9-]{0,23})_([a-z0-9]{1,12})_(\d{7})")
_CLIP_DIGITS = 7

ACCESS = ("auto", "mount", "copy")
STORIES = ("book", "other")
KINDS = ("video", "audiobook")
ROLES = ("speakers", "dub_text")
DEFAULT_SEPARATORS = ("/", "&")


# -- identifiers ----------------------------------------------------------------------------


@dataclass(frozen=True)
class MediaItemRef:
    """A media item, always named by its source and its code: ``serie-s1:e05``."""

    source: str
    code: str

    def __post_init__(self) -> None:
        if not (
            isinstance(self.source, str)
            and _NAME_RE.fullmatch(self.source)
            and isinstance(self.code, str)
            and _CODE_RE.fullmatch(self.code)
        ):
            raise MediaError(
                "a media item is named <source>:<code>: a source of lowercase letters, digits and "
                "dashes (24 at most), a code of lowercase letters and digits (12 at most)",
                {"source": repr(self.source), "code": repr(self.code)},
                code="ref",
            )

    def __str__(self) -> str:
        return f"{self.source}:{self.code}"


def parse_ref(text: str) -> MediaItemRef:
    """``serie-s1:e05`` -> ``MediaItemRef("serie-s1", "e05")``."""
    parts = text.split(":") if isinstance(text, str) else []
    if len(parts) != 2:
        raise MediaError(
            "a media item is named <source>:<code>, such as serie-s1:e05",
            {"media_item": repr(text)},
            code="ref",
        )
    return MediaItemRef(parts[0], parts[1])


def clip_id(ref: MediaItemRef, start: float) -> str:
    """``<source>_<code>_<start in hundredths of a second, on seven digits>``."""
    hundredths = round(start * 100)
    if not 0 <= hundredths < 10**_CLIP_DIGITS:
        raise MediaError(
            "a clip starts between 0 and {limit} seconds", code="ref", limit=10**_CLIP_DIGITS // 100
        )
    return f"{ref.source}_{ref.code}_{hundredths:0{_CLIP_DIGITS}d}"


def parse_clip_id(text: str) -> tuple[MediaItemRef, int]:
    """The media item of a clip and its start in hundredths of a second."""
    match = _CLIP_RE.fullmatch(text) if isinstance(text, str) else None
    if match is None:
        raise MediaError(
            "a clip is named <source>_<code>_<start in hundredths, seven digits>",
            {"clip": repr(text)},
            code="ref",
        )
    return MediaItemRef(match.group(1), match.group(2)), int(match.group(3))


# -- sources --------------------------------------------------------------------------------


@dataclass(frozen=True)
class Selector:
    """Chooses a track by its language and its title, never by its rank."""

    language: str | None = None
    title_includes: tuple[str, ...] = ()
    title_excludes: tuple[str, ...] = ()


@dataclass(frozen=True)
class SubtitleTrack:
    """A subtitle track and its role: ``speakers`` (who speaks, roughly when) or ``dub_text``
    (the exact text of the dub)."""

    role: str
    selector: Selector
    speaker_separators: tuple[str, ...] = DEFAULT_SEPARATORS


@dataclass(frozen=True)
class MediaItem:
    code: str
    fingerprint: str
    volume: str | None = None
    audio_stream: int | None = None
    subtitle_streams: tuple[int, ...] = ()
    start: float | None = None  # a chapter of a file: its window in seconds, both or neither
    end: float | None = None


@dataclass(frozen=True)
class Source:
    name: str
    folder: Path
    pattern: str | None
    access: str
    dub: str
    language: str
    story: str
    separate: bool
    speaker: str | None
    audio: Selector
    subtitles: tuple[SubtitleTrack, ...]
    media_items: tuple[MediaItem, ...]
    kind: str = "video"  # or "audiobook": only the files declared, one media item per chapter


# -- settings: the only place where a threshold of the media work is written ---------------


@dataclass(frozen=True)
class PrepareSettings:
    separate_slice_seconds: float = 60.0
    separate_overlap_seconds: float = 2.0
    transcribe_slice_seconds: float = 120.0
    keep_mix: bool = False
    silence_db: float = -45.0
    min_silence: float = 0.3
    voice_db: float = -50.0
    separation_gap_db: float = 30.0
    language_floor: float = 0.5
    bytes_per_second: int = 250000
    incomplete_seconds: float = 2.0
    separator: str = "htdemucs"  # one of fullcast.worker.protocol.SEPARATORS: a choice


@dataclass(frozen=True)
class ClipSettings:
    margin: float = 0.4
    min_seconds: float = 0.8
    lead: float = 0.15
    tail: float = 0.35
    window_seconds: float = 1.2
    window_hop: float = 0.6
    agreement: float = 0.9
    other_voice: float = 0.60
    far_from_centre: float = 0.50
    centre_drop: float = 0.25
    actor_change: float = 0.35
    timbre_only_share: float = 0.8
    batch: int = 12
    edge_word: float = 0.05
    edge_prob: float = 0.3
    no_speech_voiced: float = 0.15
    no_speech_prob: float = 0.2
    language_prob: float = 0.5
    clipping: float = 0.001
    edge_margin: float = 0.05
    edge_db: float = -35.0
    rematch: float = 0.8


@dataclass(frozen=True)
class GroupSettings:
    min_sentence_seconds: float = 0.8
    pause_seconds: float = 0.6
    max_unit_seconds: float = 15.0
    # these five: provisional, set from one real media item
    min_unit_seconds: float = 2.0  # a shorter unit never founds a group
    link: float = 0.55
    loose_link: float = 0.70  # a unit that founds no group is attached under this, else left out
    min_group_units: int = 3  # a group of fewer units is dissolved
    centre_link: float = 0.25  # two groups are one voice when their centres are closer
    attach: float = 0.35
    doubt: float = 0.10
    split_tighten: float = 0.7
    representatives: int = 5


@dataclass(frozen=True)
class ReferenceSettings:
    target_seconds: tuple[float, float] = (8.0, 20.0)
    gap: float = 0.35  # the default silence between two parts: the only source of this value
    gap_same_sentence: float = 0.20
    gap_min: float = 0.05
    gap_max: float = 1.00
    part_min_seconds: float = 0.8
    part_edge: float = 0.05
    part_end_pad: float = 0.10
    part_text_score: float = 0.9
    part_other_voice: float = 0.60
    draft_clip_seconds: tuple[float, float] = (1.0, 6.0)  # a clip scout draft may take
    draft_min_words: int = 2  # words of two letters or more in its text (not in timbre only)


@dataclass(frozen=True)
class RecordingSettings:
    """Which parts of a source share a recording (skills/reference/media.md, "Recordings")."""

    parts: int = 4  # the equal parts of a media item, each measured alone
    min_part_seconds: float = 60.0  # fewer parts when one would last less
    link_db: float = 1.2  # parts are one recording under this mean difference per band
    floor_weight: float = 0.2  # the noise floor counts as one more band, at this weight
    join_db: float = 1.0  # a part joins the main one within this difference of spectrum...
    join_floor_db: float = 6.0  # ...and within this difference of noise floor


@dataclass(frozen=True)
class EmotionSettings:
    # reference key -> label of the emotion model; [emotion.keys] in media.toml
    keys: tuple[tuple[str, str], ...] = (
        ("anger", "ang"),
        ("joy", "hap"),
        ("sadness", "sad"),
        ("calm", "neu"),
    )

    def label(self, key: str) -> str | None:
        return dict(self.keys).get(key)


@dataclass(frozen=True)
class LoraSettings:
    min_clips: int = 200
    min_seconds: float = 600.0
    validation_share: float = 0.05
    min_clip_seconds: float = 1.0
    rank: int = 32
    alpha: int = 32
    learning_rate: float = 1e-4
    # a run's steps: ``passes`` passes over the training part, in steps of batch * accumulation
    # clips, rounded to ``steps_rounding``, held between ``min_steps`` and ``max_steps``
    passes: int = 10
    min_steps: int = 200
    max_steps: int = 400
    steps_rounding: int = 100
    batch: int = 1
    accumulation: int = 16
    save_every: int = 100
    keep: int = 4
    # the steps between two marks: how often the host notes the progress (run.json, an event),
    # about once a minute; it sets nothing of the training, which is never cut
    slice_steps: int = 4
    seconds_per_step: float = 13.0
    compare_lines: int = 12
    # how long the trainer is given, on a pause, a stop or a game, to finish its step and save
    # its state before it is killed; at most STOP_SECONDS_MAX
    stop_seconds: float = 90.0
    warmup: int = 30
    workers: int = 2


# under the time the session gives a release of the card (``session.Timings.release_timeout``)
STOP_SECONDS_MAX = 110.0


SETTINGS: tuple[tuple[str, type], ...] = (
    ("prepare", PrepareSettings),
    ("clips", ClipSettings),
    ("groups", GroupSettings),
    ("reference", ReferenceSettings),
    ("recordings", RecordingSettings),
    ("emotion", EmotionSettings),
    ("lora", LoraSettings),
)
NOT_PROVISIONAL = ("prepare.keep_mix", "prepare.separator")


def _plain(value: Any) -> Any:
    """A setting as the documentation writes it: keys as a mapping, a pair as a list."""
    if isinstance(value, tuple) and value and isinstance(value[0], tuple):
        return dict(value)
    if isinstance(value, tuple):
        return list(value)
    return value


def provisional_values() -> dict[str, object]:
    """``{"<table>.<key>": default}`` for every setting set without a measure."""
    values: dict[str, object] = {}
    for table, cls in SETTINGS:
        for item in dataclasses.fields(cls):
            key = f"{table}.{item.name}"
            if key not in NOT_PROVISIONAL:
                values[key] = _plain(item.default)
    return values


# -- the whole file -------------------------------------------------------------------------


@dataclass(frozen=True)
class MediaConfig:
    sources: tuple[Source, ...] = ()
    prepare: PrepareSettings = field(default_factory=PrepareSettings)
    clips: ClipSettings = field(default_factory=ClipSettings)
    groups: GroupSettings = field(default_factory=GroupSettings)
    reference: ReferenceSettings = field(default_factory=ReferenceSettings)
    recordings: RecordingSettings = field(default_factory=RecordingSettings)
    emotion: EmotionSettings = field(default_factory=EmotionSettings)
    lora: LoraSettings = field(default_factory=LoraSettings)

    def source(self, name: str) -> Source:
        for source in self.sources:
            if source.name == name:
                return source
        raise MediaError(
            "no media source of that name in media/media.toml",
            {"source": name},
            code="unknown_source",
        )

    def media_item(self, ref: MediaItemRef) -> MediaItem:
        for media_item in self.source(ref.source).media_items:
            if media_item.code == ref.code:
                return media_item
        raise MediaError(
            "no media item of that code in its media source",
            {"media_item": str(ref)},
            code="unknown_media_item",
        )

    def refs(self, dub: str | None = None) -> list[MediaItemRef]:
        """Every media item (of one dub when given), by source order, then by code."""
        return [
            MediaItemRef(source.name, code)
            for source in self.sources
            if dub is None or source.dub == dub
            for code in sorted(e.code for e in source.media_items)
        ]

    def dubs(self) -> list[str]:
        return list(dict.fromkeys(source.dub for source in self.sources))

    def with_source(self, source: Source) -> MediaConfig:
        """Add ``source``, or replace the source of the same name in its place."""
        names = [s.name for s in self.sources]
        if source.name in names:
            sources = tuple(source if s.name == source.name else s for s in self.sources)
        else:
            sources = (*self.sources, source)
        return dataclasses.replace(self, sources=sources)

    def with_media_item(self, ref: MediaItemRef, media_item: MediaItem) -> MediaConfig:
        """Add ``media_item`` to its source, or replace the one of the same code in its place."""
        if media_item.code != ref.code:
            raise ValueError("the media item's code must be the code of its ref")
        source = self.source(ref.source)
        codes = [e.code for e in source.media_items]
        if ref.code in codes:
            media_items = tuple(media_item if e.code == ref.code else e for e in source.media_items)
        else:
            media_items = (*source.media_items, media_item)
        return self.with_source(dataclasses.replace(source, media_items=media_items))


def config_path(project: Project) -> Path:
    return media_dir(project) / CONFIG_NAME


def load_config(project: Project) -> MediaConfig:
    """Read ``media/media.toml``; no file is an empty config with the default settings."""
    path = config_path(project)
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return MediaConfig()
    try:
        raw = tomllib.loads(text)
    except (tomllib.TOMLDecodeError, UnicodeDecodeError) as exc:
        raise _config_error(project, path, [f"not valid TOML: {exc}"]) from None
    reader = _Reader(project)
    config = reader.config(raw)
    if reader.problems:
        raise _config_error(project, path, reader.problems)
    return config


def save_config(project: Project, config: MediaConfig) -> None:
    """Write ``media/media.toml`` atomically; settings equal to their default are left out."""
    atomic_write_text(config_path(project), _write(config))


def _config_error(project: Project, path: Path, problems: list[str]) -> MediaError:
    return MediaError(
        "{path}: {count} problem(s) in the media settings",
        {"problems": problems},
        code="config",
        project=project,
        path=path,
        count=len(problems),
    )


# -- reading --------------------------------------------------------------------------------

# the settings of [groups] the worker refuses at 0 or under
_OVER_ZERO = ("link", "loose_link", "min_group_units", "centre_link")


def _short(value: object) -> str:
    text = repr(value)
    return text if len(text) <= 60 else text[:57] + "..."


_MISSING = object()


class _Reader:
    """Validates the file and gathers every problem instead of stopping at the first."""

    def __init__(self, project: Project) -> None:
        self.project = project
        self.problems: list[str] = []

    def bad(self, where: str, problem: str) -> None:
        self.problems.append(f"{where}: {problem}")

    def keys(self, table: Mapping[str, Any], allowed: tuple[str, ...], where: str) -> None:
        for key in table:
            if key not in allowed:
                self.bad(where, f"unknown key {key!r}; allowed: {', '.join(allowed)}")

    def table(self, value: Any, where: str) -> dict[str, Any]:
        if not isinstance(value, dict):
            self.bad(where, f"expected a table, got {_short(value)}")
            return {}
        return value

    def tables(self, value: Any, where: str) -> list[dict[str, Any]]:
        if not isinstance(value, list) or not all(isinstance(v, dict) for v in value):
            self.bad(where, f"expected [[...]] tables, got {_short(value)}")
            return []
        return value

    def text(
        self,
        table: Mapping[str, Any],
        key: str,
        where: str,
        *,
        default: Any = None,
        required: bool = False,
        form: re.Pattern[str] | None = None,
        choices: tuple[str, ...] = (),
    ) -> Any:
        value = table.get(key, _MISSING)
        if value is _MISSING:
            if required:
                self.bad(where, f"missing required key {key!r}")
            return default
        if not isinstance(value, str) or not value.strip():
            self.bad(f"{where} {key}", f"expected a non-empty string, got {_short(value)}")
            return default
        if form is not None and not form.fullmatch(value):
            self.bad(f"{where} {key}", f"expected the form {form.pattern}, got {_short(value)}")
            return default
        if choices and value not in choices:
            self.bad(f"{where} {key}", f"expected one of {', '.join(choices)}, got {_short(value)}")
            return default
        return value

    def texts(self, table: Mapping[str, Any], key: str, where: str, default: tuple) -> tuple:
        value = table.get(key, _MISSING)
        if value is _MISSING:
            return default
        if not isinstance(value, list) or not all(isinstance(v, str) and v for v in value):
            self.bad(f"{where} {key}", f"expected a list of non-empty strings, got {_short(value)}")
            return default
        return tuple(value)

    def flag(self, table: Mapping[str, Any], key: str, where: str, default: bool) -> bool:
        value = table.get(key, default)
        if not isinstance(value, bool):
            self.bad(f"{where} {key}", f"expected true or false, got {_short(value)}")
            return default
        return value

    def index(self, value: Any, where: str) -> int | None:
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            self.bad(where, f"expected an integer >= 0, got {_short(value)}")
            return None
        return value

    # -- the parts of the file -----------------------------------------------------------

    def config(self, raw: Mapping[str, Any]) -> MediaConfig:
        tables = tuple(name for name, _ in SETTINGS)
        self.keys(raw, ("format", "source", *tables), "top level")
        if "format" not in raw:
            self.bad("top level", f"missing required key 'format' (format = {FORMAT})")
        elif isinstance(raw["format"], bool) or raw["format"] != FORMAT:
            self.bad("format", f"expected {FORMAT}, got {_short(raw['format'])}")
        sources = []
        names: set[str] = set()
        for number, table in enumerate(self.tables(raw.get("source", []), "[[source]]"), 1):
            source = self.source(table, f"[[source]] #{number}")
            if source is None:
                continue
            if source.name in names:
                self.bad(f"[[source]] #{number}", "a source of this name is written twice")
                continue
            names.add(source.name)
            sources.append(source)
        settings = {name: self.settings(raw.get(name, {}), name, cls) for name, cls in SETTINGS}
        stop = settings["lora"].stop_seconds
        if not 0 < stop <= STOP_SECONDS_MAX:
            limit = f"0 < stop_seconds <= {STOP_SECONDS_MAX:g}"
            self.bad("[lora] stop_seconds", f"expected {limit}, got {_short(stop)}")
        return MediaConfig(sources=tuple(sources), **settings)

    def selector(self, table: Mapping[str, Any], where: str) -> Selector:
        return Selector(
            language=self.text(table, "language", where),
            title_includes=self.texts(table, "title_includes", where, ()),
            title_excludes=self.texts(table, "title_excludes", where, ()),
        )

    def source(self, table: Mapping[str, Any], where: str) -> Source | None:
        allowed = (
            "name", "folder", "pattern", "access", "dub", "language", "story", "separate",
            "speaker", "audio", "subtitles", "media_item", "kind",
        )  # fmt: skip
        self.keys(table, allowed, where)
        before = len(self.problems)
        name = self.text(table, "name", where, required=True, form=_NAME_RE)
        folder = self.folder(table, where)
        audio_table = self.table(table.get("audio", {}), f"{where} [source.audio]")
        self.keys(audio_table, ("language", "title_includes", "title_excludes"),
                  f"{where} [source.audio]")  # fmt: skip
        subtitles = tuple(
            self.subtitle(item, f"{where} [[source.subtitles]] #{number}")
            for number, item in enumerate(self.tables(table.get("subtitles", []),
                                                      f"{where} [[source.subtitles]]"), 1)
        )  # fmt: skip
        media_items = self.media_items(table.get("media_item", []), where)
        source = Source(
            name=name or "",
            folder=folder or Path(),
            pattern=self.text(table, "pattern", where),
            access=self.text(table, "access", where, default="auto", choices=ACCESS),
            dub=self.text(table, "dub", where, default=name, form=_NAME_RE),
            language=self.text(table, "language", where, default=self.project.language),
            story=self.text(table, "story", where, default="book", choices=STORIES),
            separate=self.flag(table, "separate", where, True),
            speaker=self.text(table, "speaker", where),
            audio=self.selector(audio_table, f"{where} [source.audio]"),
            subtitles=subtitles,
            media_items=media_items,
            kind=self.text(table, "kind", where, default="video", choices=KINDS),
        )
        return None if len(self.problems) > before else source

    def folder(self, table: Mapping[str, Any], where: str) -> Path | None:
        text = self.text(table, "folder", where, required=True)
        if text is None:
            return None
        if text.startswith("~"):
            self.bad(f"{where} folder", "use an absolute path instead of ~")
            return None
        if PurePosixPath(text).is_absolute() or PureWindowsPath(text).is_absolute():
            return Path(text)
        return Path(os.path.normpath(self.project.root / text))

    def subtitle(self, table: Mapping[str, Any], where: str) -> SubtitleTrack:
        allowed = ("role", "language", "title_includes", "title_excludes", "speaker_separators")
        self.keys(table, allowed, where)
        return SubtitleTrack(
            role=self.text(table, "role", where, default="", required=True, choices=ROLES),
            selector=self.selector(table, where),
            speaker_separators=self.texts(table, "speaker_separators", where, DEFAULT_SEPARATORS),
        )

    def media_items(self, value: Any, source_where: str) -> tuple[MediaItem, ...]:
        media_items = []
        codes: set[str] = set()
        allowed = (
            "code", "fingerprint", "volume", "audio_stream", "subtitle_streams", "start", "end",
        )  # fmt: skip
        for number, table in enumerate(
            self.tables(value, f"{source_where} [[source.media_item]]"), 1
        ):
            where = f"{source_where} [[source.media_item]] #{number}"
            self.keys(table, allowed, where)
            code = self.text(table, "code", where, required=True, form=_CODE_RE)
            if code is not None and code in codes:
                self.bad(where, "a media item of this code is written twice in its source")
            if code is not None:
                codes.add(code)
            audio_stream = table.get("audio_stream")
            if audio_stream is not None:
                audio_stream = self.index(audio_stream, f"{where} audio_stream")
            streams = table.get("subtitle_streams", [])
            if not isinstance(streams, list):
                self.bad(f"{where} subtitle_streams", f"expected a list, got {_short(streams)}")
                streams = []
            start, end = self.window(table, where)
            media_items.append(
                MediaItem(
                    code=code or "",
                    fingerprint=self.text(table, "fingerprint", where, default="", required=True),
                    volume=self.text(table, "volume", where, form=_VOLUME_RE),
                    audio_stream=audio_stream,
                    subtitle_streams=tuple(
                        self.index(s, f"{where} subtitle_streams") or 0 for s in streams
                    ),
                    start=start,
                    end=end,
                )
            )
        return tuple(media_items)

    def window(self, table: Mapping[str, Any], where: str) -> tuple[float | None, float | None]:
        if "start" not in table and "end" not in table:
            return None, None
        if "start" not in table or "end" not in table:
            self.bad(where, "start and end go together")
            return None, None
        start = self.number(table["start"], f"{where} start")
        end = self.number(table["end"], f"{where} end")
        if start is not None and end is not None and not 0 <= start < end:
            self.bad(where, f"expected 0 <= start < end, got {start:g} and {end:g}")
        return start, end

    def settings(self, value: Any, name: str, cls: type) -> Any:
        where = f"[{name}]"
        table = self.table(value, where)
        fields = {item.name: item.default for item in dataclasses.fields(cls)}
        self.keys(table, tuple(fields), where)
        values: dict[str, Any] = {}
        for key, raw in table.items():
            if key not in fields:
                continue
            default = fields[key]
            spot = f"{where} {key}"
            if key == "keys":
                read = self.emotion_keys(raw, f"[{name}.keys]")
            elif key == "separator":
                from fullcast.worker.protocol import SEPARATORS

                read = self.text(table, key, where, choices=SEPARATORS)
            elif isinstance(default, tuple):
                read = self.pair(raw, spot)
            elif isinstance(default, bool):
                read = raw if isinstance(raw, bool) else None
                if read is None:
                    self.bad(spot, f"expected true or false, got {_short(raw)}")
            elif isinstance(default, int):
                read = raw if isinstance(raw, int) and not isinstance(raw, bool) else None
                if read is None:
                    self.bad(spot, f"expected an integer, got {_short(raw)}")
            else:
                read = self.number(raw, spot)
            if read is not None and cls is GroupSettings and key in _OVER_ZERO and not read > 0:
                self.bad(spot, f"expected a number over 0, got {_short(raw)}")
                read = None
            if read is not None:
                values[key] = read
        return cls(**values)

    def number(self, value: Any, where: str) -> float | None:
        if isinstance(value, bool) or not isinstance(value, int | float):
            self.bad(where, f"expected a number, got {_short(value)}")
            return None
        if not math.isfinite(value):
            self.bad(where, f"expected a finite number, got {_short(value)}")
            return None
        return float(value)

    def pair(self, value: Any, where: str) -> tuple[float, float] | None:
        if not isinstance(value, list) or len(value) != 2:
            self.bad(where, f"expected two numbers [shortest, longest], got {_short(value)}")
            return None
        low, high = (self.number(v, where) for v in value)
        if low is None or high is None:
            return None
        if not 0 < low <= high:
            self.bad(where, f"expected 0 < shortest <= longest, got {_short(value)}")
            return None
        return (low, high)

    def emotion_keys(self, value: Any, where: str) -> tuple[tuple[str, str], ...] | None:
        """The default keys, then the keys of the file: a key of the same name replaces its
        label, a new key is added after them, no default key is ever removed."""
        table = self.table(value, where)
        merged = dict(EmotionSettings().keys)
        for key, label in table.items():
            if not isinstance(label, str) or not label.strip():
                self.bad(f"{where} {key}", f"expected a non-empty string, got {_short(label)}")
                continue
            merged[key] = label
        return tuple(merged.items()) if isinstance(value, dict) else None


# -- writing --------------------------------------------------------------------------------


def _value(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        return repr(value)
    if isinstance(value, Path):
        return json.dumps(str(value), ensure_ascii=False)
    if isinstance(value, str):
        return json.dumps(value, ensure_ascii=False)
    if isinstance(value, list | tuple):
        return "[" + ", ".join(_value(v) for v in value) + "]"
    raise TypeError(f"cannot write {type(value).__name__} in media.toml")


def _key(key: str) -> str:
    return key if re.fullmatch(r"[A-Za-z0-9_-]+", key) else json.dumps(key, ensure_ascii=False)


def _selector_lines(selector: Selector) -> list[str]:
    lines = []
    if selector.language is not None:
        lines.append(f"language = {_value(selector.language)}")
    if selector.title_includes:
        lines.append(f"title_includes = {_value(selector.title_includes)}")
    if selector.title_excludes:
        lines.append(f"title_excludes = {_value(selector.title_excludes)}")
    return lines


def _source_lines(source: Source) -> list[str]:
    lines = ["[[source]]", f"name = {_value(source.name)}", f"folder = {_value(source.folder)}"]
    if source.pattern is not None:
        lines.append(f"pattern = {_value(source.pattern)}")
    lines += [
        f"access = {_value(source.access)}",
        f"dub = {_value(source.dub)}",
        f"language = {_value(source.language)}",
        f"story = {_value(source.story)}",
        f"separate = {_value(source.separate)}",
    ]
    if source.speaker is not None:
        lines.append(f"speaker = {_value(source.speaker)}")
    if source.kind != "video":
        lines.append(f"kind = {_value(source.kind)}")
    audio = _selector_lines(source.audio)
    if audio:
        lines += ["", "[source.audio]", *audio]
    for track in source.subtitles:
        lines += ["", "[[source.subtitles]]", f"role = {_value(track.role)}"]
        lines += _selector_lines(track.selector)
        if track.speaker_separators != DEFAULT_SEPARATORS:
            lines.append(f"speaker_separators = {_value(track.speaker_separators)}")
    for media_item in source.media_items:
        lines += ["", "[[source.media_item]]", f"code = {_value(media_item.code)}"]
        lines.append(f"fingerprint = {_value(media_item.fingerprint)}")
        if media_item.volume is not None:
            lines.append(f"volume = {_value(media_item.volume)}")
        if media_item.audio_stream is not None:
            lines.append(f"audio_stream = {_value(media_item.audio_stream)}")
        if media_item.subtitle_streams:
            lines.append(f"subtitle_streams = {_value(media_item.subtitle_streams)}")
        if media_item.start is not None:
            lines += [f"start = {_value(media_item.start)}", f"end = {_value(media_item.end)}"]
    return lines


def _settings_lines(name: str, settings: Any) -> list[str]:
    changed = {
        item.name: getattr(settings, item.name)
        for item in dataclasses.fields(settings)
        if getattr(settings, item.name) != item.default
    }
    keys = changed.pop("keys", None)
    lines: list[str] = []
    if changed:
        lines += ["", f"[{name}]", *(f"{key} = {_value(v)}" for key, v in changed.items())]
    if keys is not None:
        # the file adds to the default keys: only the new keys and changed labels are written
        defaults = dict(EmotionSettings().keys)
        added = [(k, v) for k, v in keys if defaults.get(k) != v]
        lines += ["", f"[{name}.keys]", *(f"{_key(k)} = {_value(v)}" for k, v in added)]
    return lines


def _write(config: MediaConfig) -> str:
    lines = [f"format = {FORMAT}"]
    for source in config.sources:
        lines += ["", *_source_lines(source)]
    for name, _ in SETTINGS:
        lines += _settings_lines(name, getattr(config, name))
    return "\n".join(lines) + "\n"
