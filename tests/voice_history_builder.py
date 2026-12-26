"""Records of earlier takes of a voice, as a project that made many of them holds."""

from __future__ import annotations

from fullcast.casting.cast import Cast
from fullcast.engine import cache
from fullcast.engine.keys import FileHashes
from fullcast.quality.transcript import (
    Transcript,
    VoiceDistances,
    add_voice_distances,
    write_take_record,
)
from fullcast.quality.verdict import Verdict
from fullcast.quality.voice_centre import current_print


def around(usual: float, spread: float, count: int = 40) -> list[float]:
    """``count`` distances of median ``usual`` whose spread is ``spread``."""
    step = spread / 1.4826
    return [usual + (n % 5 - 2) * step for n in range(count)]


def centre_of(project, voice: str, volume: str = "vol01") -> str:
    return current_print(Cast.load(project, volume), voice, FileHashes(None))


def earlier_takes(project, voice: str, distances, seconds: float = 2.0) -> None:
    centre = centre_of(project, voice)
    folder = cache.take_audio(project.root, "x").parent
    folder.mkdir(parents=True, exist_ok=True)
    for n, distance in enumerate(distances):
        record = VoiceDistances(round(distance, 4), 0.5, seconds, centre)
        write_take_record(folder / f"{centre[:8]}{n:04x}.wav", Transcript("x", "en"),
                          Verdict(1.0), 1, None, record)  # fmt: skip


def measured(project, key: str, voice: str, distance: float, seconds: float = 2.0,
             centre: str | None = None) -> None:  # fmt: skip
    """Give the stored take ``key`` its distance."""
    centre = centre or centre_of(project, voice)
    assert add_voice_distances(cache.take_audio(project.root, key),
                               VoiceDistances(distance, 0.5, seconds, centre))  # fmt: skip
