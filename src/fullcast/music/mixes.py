"""Mixed chapters on the host: their source, their print, and the pair of files they make.

A mix is ``build/chapters/<vol>/<CC>.mix.flac`` (written by the worker under the provisional
name ``<CC>.mix.flac.part``, renamed here) and ``<CC>.mix.json``, written after the audio. The
voice chapter (``CC.wav`` and its timeline) is never changed. ``CC.mix.json`` holds numbers,
ids, digests and codes only: never a text nor a title.

A chapter's print says whether its mix is still the one its inputs would make: the digest of
its source (its plan), the settings, the versions of the rendering and of the geometry, the
part of each cited track's sheet that changes the mix (``sheet_digest``), and, by size and
time, the voice chapter, its timeline and the decodings it cites. A chapter
assembled again is mixed again; the others are not.
"""

from __future__ import annotations

import json
import os
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from fullcast.music import paths, placing
from fullcast.music.paths import MusicError
from fullcast.music.plans import load_plan, plan_digest
from fullcast.music.settings import load_settings, settings_digest
from fullcast.music.sheets import load_sheet, sheet_digest
from fullcast.project import Project
from fullcast.spoilers import atomic_write_text

MIX_FORMAT = 1
RENDERER = 1  # the version of the rendering (fullcast.worker.music_render)


@dataclass(frozen=True)
class Source:
    """What a chapter's mix is made from: its plan, and its parts of the bookends plan."""

    plan: Path | None
    parts: tuple[Mapping[str, Any], ...] = ()


def chapter_source(project: Project, volume: str, chapter: str) -> Source | None:
    """The source of ``chapter``; None without a plan, or with a plan without cues."""
    plan = load_plan(project, volume, chapter)
    if plan is None or not plan.cues:
        return None
    return Source(paths.plan_path(project, volume, chapter), ())


def volume_sources(project: Project, volume: str, chapters: Sequence[str]) -> dict[str, Source]:
    """The sources of ``chapters`` that have one, in the order given."""
    found = {}
    for chapter in chapters:
        source = chapter_source(project, volume, chapter)
        if source is not None:
            found[chapter] = source
    return found


def chapter_print(project: Project, volume: str, chapter: str) -> str | None:
    """The chapter's print (module docstring); None without a source."""
    from fullcast.assembly.chapter import chapter_path, timeline_path
    from fullcast.produce_state import Print

    source = chapter_source(project, volume, chapter)
    if source is None:
        return None
    plan = load_plan(project, volume, chapter)
    assert plan is not None
    found = Print(project.root, "music-chapter", plan_digest(project, volume, chapter),
                  list(source.parts), settings_digest(load_settings(project)), RENDERER,
                  placing.GEOMETRY)  # fmt: skip
    audio = chapter_path(project.root, volume, chapter)
    found.stat(audio)
    found.stat(timeline_path(audio))
    for track in dict.fromkeys(cue.track for cue in plan.cues):
        found.stat(paths.decoded_path(project, track))
        sheet = load_sheet(project, track)
        if sheet.vocals == "sung":  # the one field of a sheet the job reads (chapter_job)
            found.add(track, sheet_digest(sheet))
    return found.digest()


@dataclass(frozen=True)
class MixInfo:
    """``CC.mix.json`` (docs/music.md)."""

    format: int
    volume: str
    chapter: str
    kind: str
    renderer: int
    geometry: int
    audio: str
    audio_size: int
    audio_mtime_ns: int
    rate: int
    channels: int
    samples: int
    seconds: float
    voice: dict[str, int]
    voice_offset: int
    tail: int
    source: dict[str, str | None]
    settings_sha256: str
    fingerprint: str
    cues: tuple[dict[str, Any], ...]
    coverage: float
    warnings: tuple[str, ...]


_FIELDS = tuple(MixInfo.__dataclass_fields__)


def part_path(project: Project, volume: str, chapter: str) -> Path:
    """Where the worker writes the mix before the host renames it."""
    mix = paths.mix_path(project, volume, chapter)
    return mix.with_name(mix.name + ".part")


def write_mix(
    project: Project, volume: str, chapter: str, rendered: Any, fingerprint: str
) -> MixInfo:
    """Rename the worker's ``.part`` to ``CC.mix.flac``, then write ``CC.mix.json`` from
    ``rendered`` (a ``MusicRendered``) and the chapter's print taken before the rendering."""
    from fullcast.assembly.chapter import chapter_path, read_chapter

    audio = paths.mix_path(project, volume, chapter)
    os.replace(part_path(project, volume, chapter), audio)
    stat = audio.stat()
    timeline = read_chapter(chapter_path(project.root, volume, chapter), project)
    cues = tuple(
        {"id": c.id, "kind": c.kind, "chain": c.chain, "track": c.track,
         "pcm_sha256": c.pcm_sha256, "start_sample": c.start_sample,
         "end_sample": c.end_sample, "track_to": c.track_to, "shift_s": c.shift_s,
         "path": list(c.path), "gain_db": c.gain_db}
        for c in rendered.cues
    )  # fmt: skip
    info = MixInfo(
        format=MIX_FORMAT, volume=volume, chapter=chapter, kind="chapter",
        renderer=RENDERER, geometry=placing.GEOMETRY, audio=audio.name,
        audio_size=stat.st_size, audio_mtime_ns=stat.st_mtime_ns, rate=placing.RATE,
        channels=2, samples=rendered.samples, seconds=round(rendered.samples / placing.RATE, 3),
        voice={"audio_size": timeline.audio_size, "audio_mtime_ns": timeline.audio_mtime_ns,
               "samples": timeline.samples, "rate": timeline.rate},
        voice_offset=rendered.voice_offset, tail=rendered.tail,
        source={"plan_sha256": plan_digest(project, volume, chapter), "bookends_sha256": None},
        settings_sha256=settings_digest(load_settings(project)), fingerprint=fingerprint,
        cues=cues, coverage=rendered.coverage, warnings=tuple(rendered.warnings),
    )  # fmt: skip
    body = asdict(info)
    body["cues"], body["warnings"] = list(info.cues), list(info.warnings)
    text = json.dumps(body, indent=2, ensure_ascii=True) + "\n"
    atomic_write_text(paths.mix_info_path(project, volume, chapter), text)
    return info


def read_mix(project: Project, volume: str, chapter: str) -> MixInfo | None:
    """The mix of ``chapter``; None unless both files exist. ``MusicError`` for a pair that
    does not belong together (the audio is not the one the JSON describes)."""
    audio = paths.mix_path(project, volume, chapter)
    info_path = paths.mix_info_path(project, volume, chapter)
    try:
        stat = audio.stat()
        text = info_path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return None
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        data = None
    if not isinstance(data, dict) or set(data) != set(_FIELDS) or data["format"] != MIX_FORMAT:
        raise MusicError("{path}: not a mix description of this version", project=project,
                         volume=volume, path=info_path)  # fmt: skip
    data["cues"], data["warnings"] = tuple(data["cues"]), tuple(data["warnings"])
    info = MixInfo(**data)
    if (stat.st_size, stat.st_mtime_ns) != (info.audio_size, info.audio_mtime_ns):
        raise MusicError("{path}: the mix and its description do not match; render it again",
                         project=project, volume=volume, path=audio)  # fmt: skip
    return info


def is_fresh(project: Project, volume: str, chapter: str) -> bool:
    """Whether the mix exists, its pair agrees, and it carries the chapter's print."""
    try:
        info = read_mix(project, volume, chapter)
    except MusicError:
        return False
    return info is not None and info.fingerprint == chapter_print(project, volume, chapter)
