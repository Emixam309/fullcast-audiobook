"""Which reference carries a line. The emotion reaches the voice model only through the
reference, so a silent fallback (another emotion, the narrator instead of a character) is
never made: every fallback is written in cast.json by a person, for one voice.

Order: the forced ``ref``, ``register:<register>``, the exact nuance, the nuance translated
by nuances.tsv, the family; then, in the same order, the fallbacks written for that voice.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from fullcast.annotation.model import Segment
from fullcast.casting.cast import Cast
from fullcast.casting.cast_file import REGISTER_PREFIX
from fullcast.casting.errors import CastingError

# Advice only, shown to the person who writes a fallback; never applied on its own.
SUGGESTED_NEIGHBOURS = {
    "tension": ("anger", "worry", "fear", "solemn", "surprise"),
    "fear": ("worry", "tension", "surprise", "sadness"),
    "anger": ("tension", "solemn", "surprise"),
    "worry": ("fear", "tension", "sadness", "tenderness"),
    "surprise": ("worry", "joy", "tension"),
    "sadness": ("worry", "tenderness", "solemn"),
    "tenderness": ("joy", "sadness", "calm"),
    "joy": ("tenderness", "surprise"),
    "solemn": ("calm", "sadness", "tension"),
    "calm": (),
}
SHOUT_NEIGHBOURS = ("anger", "tension", "fear", "surprise")


@dataclass(frozen=True)
class Resolution:
    """``voice`` is the cast.json voice that carries the line (a lender for a borrowed
    voice); ``ref`` the absolute path of the reference; ``lora`` the absolute path of the
    LoRA folder; ``fallback`` true when ``key`` comes from a fallback written in cast.json."""

    voice: str
    key: str
    ref: Path
    lora: Path | None
    timbre_only: bool
    fallback: bool

    @property
    def transcript(self) -> Path:
        """The words spoken in the reference: the ``.txt`` file next to it."""
        return self.ref.with_suffix(".txt")


def default_register(segment: Segment) -> str:
    return segment.register or ("narration" if segment.kind == "narr" else "dialogue")


def suggestion(family: str | None, register: str) -> str:
    """Neighbours a person may choose to write as a fallback (text only)."""
    near = list(SUGGESTED_NEIGHBOURS.get(family or "", ()))
    if register == "shout":
        near = [f for f in SHOUT_NEIGHBOURS if f != family] + [
            f for f in near if f not in SHOUT_NEIGHBOURS
        ]
    if family != "calm" and "calm" not in near:
        near.append("calm")
    if not near:
        return "add a reference for this emotion"
    lines = "shouted lines" if register == "shout" else "other lines"
    return f"{lines}: add a reference, or write a fallback; usual neighbours: " + ", ".join(near)


def _fail(cast: Cast, segment: Segment, message: str, need: str, **details: Any) -> CastingError:
    return CastingError(
        message,
        {"segment": segment.id, "voice": segment.voice, **details},
        need=need,
        volume=cast.volume,
        project=cast.project,
    )


def candidates(segment: Segment, nuances: Mapping[str, str]) -> list[str]:
    """Keys tried before any fallback, most precise first, without repeats."""
    nuance = segment.nuance.strip()
    keys = [
        REGISTER_PREFIX + default_register(segment),
        nuance,
        nuances.get(nuance),
        segment.family,
    ]
    out: list[str] = []
    for key in keys:
        if key and key not in out:
            out.append(key)
    return out


def resolve(segment: Segment, cast: Cast, nuances: Mapping[str, str] | None = None) -> Resolution:
    """The reference for ``segment``; raises ``CastingError`` (with ``need`` set) when the
    cast has none and no fallback is written. ``nuances`` defaults to the cast's table."""
    if nuances is not None:
        return _resolve(segment, cast, nuances)
    key = (segment.kind, segment.ignore, segment.voice, segment.family, segment.nuance,
           segment.register, segment.ref)  # fmt: skip
    if key not in cast._resolved:  # a refusal names its line: never kept
        cast._resolved[key] = _resolve(segment, cast, cast.nuances)
    return cast._resolved[key]


def _resolve(segment: Segment, cast: Cast, nuances: Mapping[str, str]) -> Resolution:
    if segment.kind in ("break", "silent") or segment.ignore:
        raise _fail(cast, segment, "this segment is not read and needs no voice", "none")
    if not segment.voice or not segment.family:
        raise _fail(cast, segment, "this segment has no voice or no family", "decision")
    name = cast.voice_name(segment.voice)
    found = cast.entry(name) if name else None
    if found is None:
        hint = (
            "list the character in characters.json, with a voice for this volume"
            if name is None
            else "add this voice to cast.json"
        )
        raise _fail(
            cast,
            segment,
            "no voice for this line in this volume",
            "voice",
            cast_voice=name,
            hint=hint,
        )
    voice_name, voice = found

    def done(key: str, fallback: bool) -> Resolution:
        return Resolution(
            voice=voice_name,
            key=key,
            ref=cast.ref_path(voice.refs[key]),
            lora=cast.lora_path(voice),
            timbre_only=voice.timbre_only,
            fallback=fallback,
        )

    if segment.ref:
        if segment.ref in voice.refs:
            return done(segment.ref, False)
        raise _fail(
            cast, segment, "the forced ref is not a reference of this voice", "ref", ref=segment.ref
        )
    keys = candidates(segment, nuances)
    for key in keys:
        if key in voice.refs:
            return done(key, False)
    for key in keys:
        if key in voice.fallbacks:
            return done(voice.fallbacks[key], True)
    raise _fail(
        cast,
        segment,
        "no reference for this emotion and no fallback written in cast.json",
        "family",
        family=segment.family,
        tried=keys,
        hint=suggestion(segment.family, default_register(segment)),
    )
