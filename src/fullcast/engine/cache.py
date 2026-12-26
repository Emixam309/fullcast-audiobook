"""Where kept takes and prepared references live, and whether a take is made.

::

    build/takes/<key>.wav                the kept take: mono float32 WAV at the engine's rate,
                                         trimmed (a speech tag: the tag alone)
    build/takes/<key>.transcript.json    its record: transcript, verdict, tries, loudness
                                         gain, voice distances
                                         (``quality.transcript.write_take_record``)
    build/cache/refs/<digest>.wav        a reference as the engine hears it (``engine.refs``)
    build/cache/refs/<digest>.latents    its latents, encoded once by the engine
    build/cache/file_hashes.json         hashes of references and LoRAs (``engine.keys``)

Names are hashes only: reference file names are story information.

A take is stored in two atomic steps, the audio first, then its record. It is made only when
both are there and the record holds a verdict, so a crash between the two is seen as
missing and the take is made again; a record never describes other audio than its own.

Standard library only (the host asks what is missing before starting any container).
"""

from __future__ import annotations

import hashlib
import json
import os
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Any

from fullcast.engine import settings
from fullcast.engine.keys import TAKES_DIR
from fullcast.engine.settings import ENGINE_IDENTITY
from fullcast.quality.transcript import read_take_record, transcript_path, write_take_record

REFS_DIR = Path("build") / "cache" / "refs"


def take_audio(root: Path, key: str) -> Path:
    """The kept audio of take ``key`` (``engine.keys.take_path`` for a project)."""
    return Path(root) / TAKES_DIR / f"{key}.wav"


def is_made(root: Path, key: str) -> bool:
    """Whether take ``key`` is stored whole: its audio, and a record with a verdict."""
    audio = take_audio(root, key)
    if not audio.is_file():
        return False
    record = read_take_record(audio)
    return record is not None and record.verdict is not None


def missing_takes(root: Path, takes: Iterable[Any]) -> list[Any]:
    """The takes still to make, one per key, in the order given."""
    seen: set[str] = set()
    out = []
    for take in takes:
        if take.key in seen:
            continue
        seen.add(take.key)
        if not is_made(root, take.key):
            out.append(take)
    return out


def store_take(audio: Path, samples: Any, rate: int, transcript: Any, verdict: Any,
               attempts: int, *, voice_distances: Any = None, timing: dict | None = None,
               clock: Callable[[], float] | None = None) -> None:  # fmt: skip
    """Store a kept take: its audio, then its record (module docstring), with the take's
    loudness gain measured on the bytes written (the assembly then does not measure it) and
    its voice's distances as judged (``quality.transcript.VoiceDistances``).
    ``timing``: given, gets ``gain_s``, the seconds of that measure on ``clock`` (the caller
    that times the whole storing gives its own: two clocks do not compare)."""
    import time

    from fullcast.assembly.loudness import record_gain
    from fullcast.engine.wav import wav_bytes

    audio.parent.mkdir(parents=True, exist_ok=True)
    # an older record goes first: never a record next to audio it does not describe
    transcript_path(audio).unlink(missing_ok=True)
    temporary = audio.with_name(audio.name + ".part")
    raw = wav_bytes(samples, rate)
    temporary.write_bytes(raw)
    os.replace(temporary, audio)
    clock = clock or time.perf_counter
    begun = clock()
    gain = record_gain(raw)
    if timing is not None:
        timing["gain_s"] = clock() - begun
    write_take_record(audio, transcript, verdict, attempts, gain, voice_distances)


def forget_take(audio: Path) -> None:
    """Remove a stored take and its record (the record first: never a record alone)."""
    transcript_path(audio).unlink(missing_ok=True)
    audio.unlink(missing_ok=True)


# -- references -----------------------------------------------------------------------------


def reference_digest(ref_sha: str) -> str:
    """Name of a prepared reference: its content and how it is prepared and encoded."""
    inputs = [ref_sha, *settings.reference_preparation(), ENGINE_IDENTITY]
    return hashlib.sha256(json.dumps(inputs).encode()).hexdigest()[:32]


def prepared_reference(root: Path, ref_sha: str) -> Path:
    return Path(root) / REFS_DIR / f"{reference_digest(ref_sha)}.wav"


def reference_latents(root: Path, ref_sha: str) -> Path:
    return Path(root) / REFS_DIR / f"{reference_digest(ref_sha)}.latents"
