"""A take: one text sent to the engine with one reference and its settings. Plain data.

A plan travels to the worker and back as JSON (``to_dict``/``from_dict``); paths in it are
relative to the project when inside it, so that a plan read on another machine, or by the
engine container, means the same files.
"""

from __future__ import annotations

import dataclasses
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class Take:
    """One take of a chapter.

    - ``key``: the cache key (``engine.keys.take_key``); equal keys are one generation.
    - ``line_key``: the line's own inputs (``keys.line_key``); retakes are numbered by it.
    - ``segment_ids``: the segments read in this take (several when neighbours of one voice
      are merged; one segment cut at sentence ends gives several takes with the same ids).
    - ``text``: sent to the engine. ``original``: the book's words for the same take, before
      the lexicon and the language rules. For a speech tag both start with the carrier.
    - ``carrier``: the last words of the line before a speech tag, spoken in front of the tag
      and cut off afterwards ("" for any other take); ``tag_text``: the tag alone, as sent.
    - ``voice``: the cast.json voice; ``ref_key``: its reference key used; ``ref``: the
      reference file; ``ref_text``: its transcript (None for a timbre-only voice); ``lora``:
      the LoRA folder or None. Paths are project-relative (POSIX) when inside the project.
      ``ref_sha`` and ``lora_sha``: the hashes the key was made from, for the engine to
      compare with the files it loads.
    - ``pause_before``: seconds of silence before this take in the chapter.
    """

    key: str
    line_key: str
    segment_ids: tuple[str, ...]
    text: str
    original: str
    voice: str
    ref_key: str
    ref: str
    ref_text: str | None
    lora: str | None
    ref_sha: str
    lora_sha: str | None
    steps: int
    cfg: float
    timbre_only: bool
    carrier: str
    tag_text: str
    is_shout: bool
    retake: int
    pause_before: float

    def to_dict(self) -> dict[str, Any]:
        out = dataclasses.asdict(self)
        out["segment_ids"] = list(self.segment_ids)
        return out

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> Take:
        """A take from its JSON form; unknown, missing or mistyped fields are refused."""
        names = {f.name for f in dataclasses.fields(cls)}
        if set(data) != names:
            raise ValueError(
                f"take fields differ: unknown {sorted(set(data) - names)}, "
                f"missing {sorted(names - set(data))}"
            )
        values = {name: _checked(name, data[name]) for name in names}
        return cls(**values)

    def worker_fields(self, seed: int, output: str) -> dict[str, Any]:
        """The fields of the worker's ``Take`` message (``worker.protocol``) for one seed.
        Paths are given as in the plan; the session rewrites them into worker paths."""
        return {
            "id": self.key,
            "text": self.text,
            "output": output,
            "reference": self.ref,
            "reference_text": self.ref_text,
            "seed": seed,
            "steps": self.steps,
            "cfg": self.cfg,
            "lora": self.lora,
        }


_STRINGS = {
    "key",
    "line_key",
    "text",
    "original",
    "voice",
    "ref_key",
    "ref",
    "ref_sha",
    "carrier",
    "tag_text",
}
_OPTIONAL_STRINGS = {"ref_text", "lora", "lora_sha"}


def _checked(name: str, value: Any) -> Any:
    def wrong() -> ValueError:
        return ValueError(f"take field {name}: unexpected {type(value).__name__}")

    if name in _STRINGS:
        if not isinstance(value, str):
            raise wrong()
    elif name in _OPTIONAL_STRINGS:
        if value is not None and not isinstance(value, str):
            raise wrong()
    elif name in ("steps", "retake"):
        if isinstance(value, bool) or not isinstance(value, int):
            raise wrong()
    elif name in ("cfg", "pause_before"):
        if isinstance(value, bool) or not isinstance(value, int | float):
            raise wrong()
        value = float(value)
    elif name in ("timbre_only", "is_shout"):
        if not isinstance(value, bool):
            raise wrong()
    elif name == "segment_ids":
        if not isinstance(value, list | tuple) or not all(isinstance(i, str) for i in value):
            raise wrong()
        value = tuple(value)
    return value


@dataclass(frozen=True)
class Skipped:
    """Segments that give no take: ``ignored`` (flagged ``ignore``), ``silent`` (a quote with
    nothing to say) or ``nothing_to_say`` (nothing sayable left once the lexicon, the language
    rules and the segment's respelling are applied: a line of removed interjections)."""

    segment_ids: tuple[str, ...]
    reason: str


@dataclass(frozen=True)
class Plan:
    """The takes of one chapter in reading order (iterate over it), and what was skipped."""

    volume: str
    chapter: str
    takes: tuple[Take, ...]
    skipped: tuple[Skipped, ...] = ()

    def __iter__(self) -> Iterator[Take]:
        return iter(self.takes)

    def __len__(self) -> int:
        return len(self.takes)

    def to_dict(self) -> dict[str, Any]:
        return {
            "volume": self.volume,
            "chapter": self.chapter,
            "takes": [t.to_dict() for t in self.takes],
            "skipped": [
                {"segment_ids": list(s.segment_ids), "reason": s.reason} for s in self.skipped
            ],
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> Plan:
        return cls(
            volume=str(data["volume"]),
            chapter=str(data["chapter"]),
            takes=tuple(Take.from_dict(t) for t in data["takes"]),
            skipped=tuple(
                Skipped(tuple(s["segment_ids"]), str(s["reason"])) for s in data["skipped"]
            ),
        )


def by_steps(takes: Iterator[Take] | list[Take]) -> dict[int, list[Take]]:
    """Distinct takes (one per key) grouped by step count, in first-use order: the engine
    restarts between step counts (docs/design/engine-steps.md), so work is done per group."""
    groups: dict[int, list[Take]] = {}
    seen: set[str] = set()
    for take in takes:
        if take.key not in seen:
            seen.add(take.key)
            groups.setdefault(take.steps, []).append(take)
    return groups
