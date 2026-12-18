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
Refused before anything is written: an empty plan; a take not made (no audio, or no record
with a verdict), with the missing keys, never a silent gap; a take that cannot be read (cut
short, malformed); takes at several rates; a chapter too long for one WAV file.

The audio and its timeline are written as ``.part`` files, then renamed, the audio first. The
timeline names the size and modification time of its audio: ``read_chapter`` refuses a pair
that does not match (a crash between the two renames leaves new audio next to the old
timeline). Standard library only.
"""

from __future__ import annotations

import hashlib
import json
import os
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
TIMELINE_FORMAT = 2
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
    """One take in the chapter: its key, a mark of its audio's content (a take made again
    under the same key has another), its segments, the silence before it and where it is,
    in samples and seconds (``end`` excluded)."""

    key: str
    mark: str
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
            "mark": self.mark,
            "segment_ids": list(self.segment_ids),
            "pause": round(self.pause, 6),
            "start": round(self.start, 6),
            "end": round(self.end, 6),
            "start_sample": self.start_sample,
            "end_sample": self.end_sample,
        }


@dataclass(frozen=True)
class Timeline:
    """Where every take of a chapter is, and which audio file it describes (its size and
    modification time). Hashes, ids and numbers only: no text."""

    volume: str
    chapter: str
    rate: int
    audio: str
    takes: tuple[TimelineEntry, ...]
    audio_size: int = 0
    audio_mtime_ns: int = 0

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
            "audio_size": self.audio_size,
            "audio_mtime_ns": self.audio_mtime_ns,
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
                    mark=str(item["mark"]),
                    segment_ids=tuple(str(i) for i in item["segment_ids"]),
                    pause_samples=start - previous_end,
                    start_sample=start,
                    end_sample=int(item["end_sample"]),
                    rate=rate,
                )
            )
            previous_end = takes[-1].end_sample
        return cls(str(data["volume"]), str(data["chapter"]), rate, str(data["audio"]),
                   tuple(takes), int(data["audio_size"]),
                   int(data["audio_mtime_ns"]))  # fmt: skip


@dataclass(frozen=True)
class ChapterAudio:
    path: Path
    timeline: Timeline
    extracts: tuple[Path, ...] = ()
    relisten: Any = None  # ``relisten.Relisten`` when extracts were written


def chapter_path(root: Path, volume: str, chapter: str) -> Path:
    return Path(root) / CHAPTERS_DIR / volume / f"{chapter}.wav"


def timeline_path(audio: Path) -> Path:
    return audio.with_name(audio.stem + TIMELINE_SUFFIX)


def _read_timeline(path: Path) -> Timeline | None:
    try:
        return Timeline.from_dict(json.loads(Path(path).read_text(encoding="utf-8")))
    except (OSError, ValueError, KeyError, TypeError):
        return None


def read_chapter(audio: Path, project: Any = None) -> Timeline:
    """The timeline of the chapter ``audio``, refused when the two do not belong together
    (no timeline, or audio of another size or time than the one it describes). The only way
    to read a timeline: never without the audio it describes."""
    audio = Path(audio)
    timeline = _read_timeline(timeline_path(audio))
    try:
        stat = audio.stat()
    except OSError:
        stat = None
    if (
        timeline is None
        or stat is None
        or (stat.st_size, stat.st_mtime_ns) != (timeline.audio_size, timeline.audio_mtime_ns)
    ):
        raise AssemblyError(
            "{path}: the chapter and its timeline do not match (an assembly was interrupted, "
            "or the file was changed); assemble the chapter again",
            project=project,
            path=audio,
        )
    return timeline


def audio_mark(raw: bytes) -> str:
    """A mark of a take's content: its audio bytes hashed (read anyway to assemble it)."""
    return hashlib.blake2b(raw, digest_size=8).hexdigest()


class GainCache:
    """The loudness gain of each take, by key and audio mark: a take made again under the
    same key is measured again, and every take when the level or the measure changes."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.entries: dict[str, list[Any]] = {}
        self.changed = False
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if (
                isinstance(data, dict)
                and isinstance(data.get("takes"), dict)
                and data.get("evening") == self.evening()
            ):
                self.entries = data["takes"]
        except (OSError, ValueError):
            pass  # no cache, or gains for another level or measure: every take is measured

    @staticmethod
    def evening() -> list[Any]:
        """What the cached gains were measured for: the level and the measure."""
        return [loudness.TAKE_LOUDNESS_LUFS, loudness.MEASURE_VERSION]

    def gain(self, key: str, mark: str, samples: Any, rate: int) -> float | None:
        cached = self.entries.get(key)
        if cached and cached[0] == mark:
            return cached[1]
        gain = loudness.take_gain(samples, rate)
        self.entries[key] = [mark, gain]
        self.changed = True
        return gain

    def save(self) -> None:
        if self.changed:
            data = {"format": 2, "evening": self.evening(), "takes": self.entries}
            body = json.dumps(data, sort_keys=True)
            atomic_write_text(self.path, body + "\n")
            self.changed = False


@dataclass(frozen=True)
class TakeState:
    verdict: Verdict
    rate: int
    count: int


def read_take_states(plan: Plan, root: Path, project: Any = None) -> dict[str, TakeState]:
    """Verdict, rate and length of every take of the plan (headers only). Refused, with
    the keys (counted past ``read_up_to``): takes not made, then takes unreadable."""
    states: dict[str, TakeState] = {}
    missing: list[str] = []
    unreadable: list[str] = []
    for take in plan:
        if take.key in states or take.key in missing or take.key in unreadable:
            continue
        audio = cache.take_audio(root, take.key)
        record = read_take_record(audio) if audio.is_file() else None
        if record is None or record.verdict is None:
            missing.append(take.key)
            continue
        try:
            rate, count = wav.info(audio)
        except (OSError, ValueError):
            unreadable.append(take.key)
            continue
        states[take.key] = TakeState(record.verdict, rate, count)
    if missing:
        raise MissingTakes(missing, plan, project)
    if unreadable:
        raise AssemblyError(
            "{where}: {count} take(s) unreadable (cut short or malformed); make them again",
            {"unreadable keys": unreadable},
            project=project,
            volume=plan.volume,
            where=Path(plan.volume) / plan.chapter,
            count=len(unreadable),
        )
    return states


def _refuse(plan: Plan, project: Any, message: str, **params: Any) -> AssemblyError:
    return AssemblyError(message, project=project, volume=plan.volume,
                         where=Path(plan.volume) / plan.chapter, **params)  # fmt: skip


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
    ``cache_root``) and its timeline next to it. With ``relisten``, the extracts to listen to
    again (``assembly.relisten``); without, the previous extracts are removed and the places
    changed since they were offered stay to be offered next time. ``project`` is used for
    messages only.
    """
    from fullcast.assembly import relisten as relistening

    if not plan.takes:
        raise _refuse(plan, project, "{where}: no takes to assemble")
    root = Path(cache_root)
    states = read_take_states(plan, root, project)
    rates = {state.rate for state in states.values()}
    if len(rates) > 1:
        raise _refuse(plan, project, "{where}: the takes have {count} different sample rates; "
                      "they cannot be put end to end", count=len(rates))  # fmt: skip
    rate = rates.pop()
    pauses = [int(rate * take.pause_before) if index else 0 for index, take in enumerate(plan)]
    planned = sum(pauses) + sum(states[take.key].count for take in plan)
    if planned > wav.MAX_SAMPLES:
        raise _refuse(plan, project, "{where}: too long for one WAV file ({hours} h)",
                      hours=round(planned / rate / 3600, 1))  # fmt: skip
    out = Path(out) if out is not None else chapter_path(root, plan.volume, plan.chapter)
    gains = GainCache(root / GAINS_FILE)
    entries: list[TimelineEntry] = []
    writer = wav.WavWriter(out, rate, planned=planned, rename=False)
    try:
        with writer:
            for take, pause in zip(plan, pauses, strict=True):
                writer.write_silence(pause)
                start = writer.count
                raw = cache.take_audio(root, take.key).read_bytes()
                samples, _ = wav.samples_from_bytes(raw, cache.take_audio(root, take.key))
                mark = audio_mark(raw)
                writer.write(loudness.apply_gain(samples, gains.gain(take.key, mark, samples,
                                                                     rate)))  # fmt: skip
                entries.append(TimelineEntry(take.key, mark, take.segment_ids, pause, start,
                                             writer.count, rate))  # fmt: skip
        stat = writer.part.stat()
        timeline = Timeline(plan.volume, plan.chapter, rate, out.name, tuple(entries),
                            stat.st_size, stat.st_mtime_ns)  # fmt: skip
        target = timeline_path(out)
        part = target.with_name(target.name + ".part")
        part.write_text(json.dumps(timeline.to_dict(), indent=1) + "\n", encoding="utf-8")
        # the audio first: until the timeline follows, read_chapter refuses the pair
        os.replace(writer.part, out)
        os.replace(part, target)
    except BaseException:
        writer.part.unlink(missing_ok=True)
        timeline_path(out).with_name(timeline_path(out).name + ".part").unlink(missing_ok=True)
        raise
    finally:
        gains.save()
    if not relisten:
        relistening.clear_extracts(relistening.folder_for(root, plan))
        return ChapterAudio(out, timeline)
    return _with_extracts(plan, timeline, out, states, root)


def _with_extracts(plan: Plan, timeline: Timeline, audio: Path, states: dict[str, TakeState],
                   root: Path) -> ChapterAudio:  # fmt: skip
    from fullcast.assembly import relisten as relistening

    folder = relistening.folder_for(root, plan)
    result = relistening.write_extracts(plan, timeline, audio, states, folder)
    return ChapterAudio(audio, timeline, result.paths, result)


def relisten_chapter(
    plan: Plan, cache_root: Path, *, project: Any = None
) -> tuple[ChapterAudio, dict[str, TakeState]]:
    """The extracts of a chapter already assembled (``fullcast assemble --no-relisten``, then
    this), and the state of its takes. Its audio and timeline must match."""
    root = Path(cache_root)
    audio = chapter_path(root, plan.volume, plan.chapter)
    timeline = read_chapter(audio, project)
    states = read_take_states(plan, root, project)
    return _with_extracts(plan, timeline, audio, states, root), states
