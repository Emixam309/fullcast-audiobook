"""A chapter put together from its stored takes, and its timeline.

::

    build/chapters/<vol>/<chapter>.wav            the chapter: mono float32 at the takes' rate
    build/chapters/<vol>/<chapter>.timeline.json  where each take is in it (docs/formats.md)
    build/relisten/<vol>/<chapter>/               short extracts to listen to (``relisten``)
    build/cache/take_gains.json                   the loudness gain of each take, measured once

Each take, already trimmed (a speech tag already cut from its carrier), is brought to one
loudness (``loudness.even_take``) and written after the silence the plan gives it
(``Take.pause_before``), cut to whole samples as the tool replaced cut it: every instant of
its chapters counts on ``int(rate * pause)``. Nothing else is done to the takes.

The chapter is written take by take (``engine.wav.WavWriter``): one take in memory at a time.
A take not made (no audio, or no record with a verdict: ``engine.cache.is_made``) refuses the
whole chapter with the missing keys; never a silent gap. Standard library only.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from fullcast.assembly import loudness
from fullcast.engine import cache, wav
from fullcast.engine.take import Plan
from fullcast.quality.transcript import read_take_record
from fullcast.quality.verdict import Verdict
from fullcast.spoilers import FullcastError, atomic_write_text

CHAPTERS_DIR = Path("build") / "chapters"
GAINS_FILE = Path("build") / "cache" / "take_gains.json"
TIMELINE_FORMAT = 1
TIMELINE_SUFFIX = ".timeline.json"


class AssemblyError(FullcastError):
    pass


class MissingTakes(AssemblyError):
    """Takes of the chapter not made: ``keys``, in plan order (counted past the boundary)."""

    def __init__(self, keys: list[str], plan: Plan, project: Any = None) -> None:
        super().__init__(
            "{where}: {count} take(s) not made; run fullcast generate first",
            {"missing keys": keys},
            project=project,
            volume=plan.volume,
            where=Path(plan.volume) / plan.chapter,
            count=len(keys),
        )
        self.keys = keys


@dataclass(frozen=True)
class TimelineEntry:
    """One take in the chapter: its key, its segments, the silence before it and where it
    is, in samples and seconds (``end`` excluded)."""

    key: str
    segment_ids: tuple[str, ...]
    pause_samples: int
    start_sample: int
    end_sample: int
    rate: int

    @property
    def pause(self) -> float:
        return self.pause_samples / self.rate

    @property
    def start(self) -> float:
        return self.start_sample / self.rate

    @property
    def end(self) -> float:
        return self.end_sample / self.rate

    def to_dict(self) -> dict[str, Any]:
        return {
            "key": self.key,
            "segment_ids": list(self.segment_ids),
            "pause": round(self.pause, 6),
            "start": round(self.start, 6),
            "end": round(self.end, 6),
            "start_sample": self.start_sample,
            "end_sample": self.end_sample,
        }


@dataclass(frozen=True)
class Timeline:
    """Where every take of a chapter is. Hashes, ids and numbers only: no text."""

    volume: str
    chapter: str
    rate: int
    audio: str
    takes: tuple[TimelineEntry, ...]

    @property
    def samples(self) -> int:
        return self.takes[-1].end_sample if self.takes else 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "format": TIMELINE_FORMAT,
            "volume": self.volume,
            "chapter": self.chapter,
            "rate": self.rate,
            "audio": self.audio,
            "samples": self.samples,
            "seconds": round(self.samples / self.rate, 6) if self.rate else 0.0,
            "takes": [entry.to_dict() for entry in self.takes],
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> Timeline:
        if data.get("format") != TIMELINE_FORMAT:
            raise ValueError(f"timeline format {data.get('format')!r} is not {TIMELINE_FORMAT}")
        rate = int(data["rate"])
        takes = []
        previous_end = 0
        for item in data["takes"]:
            start = int(item["start_sample"])
            takes.append(
                TimelineEntry(
                    key=str(item["key"]),
                    segment_ids=tuple(str(i) for i in item["segment_ids"]),
                    pause_samples=start - previous_end,
                    start_sample=start,
                    end_sample=int(item["end_sample"]),
                    rate=rate,
                )
            )
            previous_end = takes[-1].end_sample
        return cls(str(data["volume"]), str(data["chapter"]), rate, str(data["audio"]),
                   tuple(takes))  # fmt: skip

    @classmethod
    def read(cls, path: Path) -> Timeline | None:
        """The timeline stored at ``path``; None when absent or unreadable."""
        try:
            return cls.from_dict(json.loads(Path(path).read_text(encoding="utf-8")))
        except (OSError, ValueError, KeyError, TypeError):
            return None

    def write(self, path: Path) -> None:
        atomic_write_text(path, json.dumps(self.to_dict(), indent=1) + "\n")


@dataclass(frozen=True)
class ChapterAudio:
    path: Path
    timeline: Timeline
    extracts: tuple[Path, ...] = ()


def chapter_path(root: Path, volume: str, chapter: str) -> Path:
    return Path(root) / CHAPTERS_DIR / volume / f"{chapter}.wav"


def timeline_path(audio: Path) -> Path:
    return audio.with_name(audio.stem + TIMELINE_SUFFIX)


class GainCache:
    """The loudness gain of each take, by key, with the size and time of its audio: a take
    made again under the same key (after a crash) is measured again."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.entries: dict[str, list[Any]] = {}
        self.changed = False
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, dict) and isinstance(data.get("takes"), dict):
                self.entries = data["takes"]
        except (OSError, ValueError):
            pass  # no cache: every take is measured

    @staticmethod
    def _seen(audio: Path) -> list[int]:
        stat = audio.stat()
        return [stat.st_size, stat.st_mtime_ns]

    def gain(self, key: str, audio: Path, samples: Any, rate: int) -> float | None:
        seen = self._seen(audio)
        cached = self.entries.get(key)
        if cached and cached[:2] == seen:
            return cached[2]
        gain = loudness.take_gain(samples, rate)
        self.entries[key] = [*seen, gain]
        self.changed = True
        return gain

    def save(self) -> None:
        if self.changed:
            body = json.dumps({"format": 1, "takes": self.entries}, sort_keys=True)
            atomic_write_text(self.path, body + "\n")
            self.changed = False


def _verdicts(plan: Plan, root: Path, project: Any) -> dict[str, Verdict]:
    """The verdict of every take of the plan; refused when any take is not made."""
    verdicts: dict[str, Verdict] = {}
    missing: list[str] = []
    for take in plan:
        if take.key in verdicts or take.key in missing:
            continue
        record = read_take_record(cache.take_audio(root, take.key))
        if record is None or record.verdict is None:
            missing.append(take.key)
        else:
            verdicts[take.key] = record.verdict
    if missing:
        raise MissingTakes(missing, plan, project)
    return verdicts


def _rate(plan: Plan, root: Path, project: Any) -> int:
    rates = {wav.info(cache.take_audio(root, take.key))[0] for take in plan}
    if len(rates) > 1:
        raise AssemblyError(
            "{where}: the takes have {count} different sample rates; they cannot be put end to end",
            project=project,
            volume=plan.volume,
            where=Path(plan.volume) / plan.chapter,
            count=len(rates),
        )
    return rates.pop() if rates else 0


def assemble_chapter(
    plan: Plan,
    cache_root: Path,
    *,
    out: Path | None = None,
    project: Any = None,
    relisten: bool = True,
) -> ChapterAudio:
    """Put the takes of ``plan`` end to end from the takes stored under ``cache_root`` (the
    project root, or any folder holding ``build/takes``), with their pauses.

    Writes the chapter (``out``, by default ``build/chapters/<vol>/<chapter>.wav`` under
    ``cache_root``), its timeline next to it, and, when ``relisten``, the extracts to listen
    to again (``assembly.relisten``). ``project`` is used for messages only.
    """
    from fullcast.assembly import relisten as relistening

    root = Path(cache_root)
    verdicts = _verdicts(plan, root, project)
    rate = _rate(plan, root, project)
    out = Path(out) if out is not None else chapter_path(root, plan.volume, plan.chapter)
    previous = Timeline.read(timeline_path(out))
    gains = GainCache(root / GAINS_FILE)
    entries: list[TimelineEntry] = []
    try:
        with wav.WavWriter(out, rate) as writer:
            for index, take in enumerate(plan):
                pause = int(rate * take.pause_before) if index else 0
                writer.write_silence(pause)
                start = writer.count
                audio = cache.take_audio(root, take.key)
                samples, _ = wav.read_samples(audio)
                writer.write(loudness.apply_gain(samples, gains.gain(take.key, audio, samples,
                                                                     rate)))  # fmt: skip
                entries.append(
                    TimelineEntry(take.key, take.segment_ids, pause, start, writer.count, rate)
                )
    finally:
        gains.save()
    timeline = Timeline(plan.volume, plan.chapter, rate, out.name, tuple(entries))
    timeline.write(timeline_path(out))
    extracts: tuple[Path, ...] = ()
    if relisten:
        below = {key for key, verdict in verdicts.items() if not verdict.accepted}
        extracts = relistening.write_extracts(plan, timeline, out, previous, below,
                                              relistening.folder_for(root, plan))  # fmt: skip
    return ChapterAudio(out, timeline, extracts)
