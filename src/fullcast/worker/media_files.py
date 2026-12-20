"""The media ops on files (no GPU, no model): ``media_probe``, ``media_extract``,
``media_assemble``.

- ``media_probe``: the tracks of each file, read with ffprobe. Only what ``MediaProbe`` holds
  comes out: never the file's own title, its tags or its chapter names.
- ``media_extract``: one track of a file, with ffmpeg: an audio track as FLAC at its own rate
  and channels, a subtitle track copied in its own format (a conversion would lose the
  speaker field). The format of a subtitle file is the one its output's suffix names.
- ``media_assemble``: slices of one recording joined into one FLAC file, with a linear
  crossfade where two overlap (``media_math.crossfade_join``), and its levels. Slices the
  crossfade cannot join cleanly (``media_math.join_faults``: end to end, apart, contained in
  the one before, or empty) fail their item, and nothing is written for it.

Each item fails on its own: ``missing_file`` for an input that does not exist,
``bad_request`` for an output outside the project or a request that cannot be done,
``failed`` (with the program's message) for anything else. Every op stops between two items
when it is cancelled. Outputs are written under a temporary name, renamed when whole.

The programs and the audio files go through adapters (``run``, ``read``, ``write``), replaced
by fakes in the tests; numpy and soundfile are imported in the functions.
"""

from __future__ import annotations

import json
import os
import subprocess
from collections.abc import Callable
from pathlib import Path
from typing import Any

from fullcast.worker.protocol import (
    SLICE_LEVEL_FRAME,
    Assembled,
    Extracted,
    ExtractItem,
    MediaProbe,
    MediaTrack,
)

FFMPEG = "ffmpeg"
FFPROBE = "ffprobe"
TRACK_KINDS = ("audio", "subtitle", "video")
EXTRACT_KINDS = ("audio", "subtitle")
_ERROR_TAIL = 2000  # characters of a program's error output kept in an item error

Runner = Callable[[list[str]], tuple[int, bytes, bytes]]
Reader = Callable[[Path], tuple[Any, int]]
Writer = Callable[[Path, Any, int], None]


# -- adapters ------------------------------------------------------------------------------


def run_program(argv: list[str]) -> tuple[int, bytes, bytes]:
    """Run a program to its end: its exit code, output and error output."""
    done = subprocess.run(argv, stdin=subprocess.DEVNULL, capture_output=True, check=False)
    return done.returncode, done.stdout, done.stderr


def read_audio(path: Path) -> tuple[Any, int]:
    """Samples (frames x channels, float32) of an audio file, and its rate."""
    import soundfile

    samples, rate = soundfile.read(str(path), dtype="float32", always_2d=True)
    return samples, int(rate)


def write_flac(path: Path, array: Any, rate: int) -> None:
    import soundfile

    soundfile.write(str(path), array, rate, format="FLAC")


# -- commands and answers --------------------------------------------------------------------


def probe_args(path: str) -> list[str]:
    return [FFPROBE, "-v", "error", "-print_format", "json", "-show_format", "-show_streams",
            path]  # fmt: skip


def extract_args(item: ExtractItem, source: str, output: str) -> list[str]:
    args = [FFMPEG, "-hide_banner", "-nostdin", "-nostats", "-v", "error", "-y", "-i", source,
            "-map", f"0:{item.stream}"]  # fmt: skip
    if item.kind == "audio":
        return args + ["-vn", "-sn", "-c:a", "flac", "-f", "flac", output]
    return args + ["-c:s", "copy", output]


def _number(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if number == number and number >= 0 else None


def _clock(value: Any) -> float | None:
    """A Matroska ``DURATION`` tag (``HH:MM:SS.fraction``) in seconds."""
    if not isinstance(value, str) or value.count(":") != 2:
        return None
    hours, minutes, seconds = value.split(":")
    try:
        return int(hours) * 3600 + int(minutes) * 60 + float(seconds)
    except ValueError:
        return None


def _text(value: Any) -> str:
    return value if isinstance(value, str) else ""


def parse_probe(answer: bytes) -> MediaProbe:
    """``MediaProbe`` from ffprobe's JSON. A track without a length of its own takes the
    file's. Raises ``ValueError`` for an answer that is not ffprobe's."""
    data = json.loads(answer)
    if not isinstance(data, dict) or not isinstance(data.get("streams"), list):
        raise ValueError("ffprobe gave no list of tracks")
    container = data.get("format") if isinstance(data.get("format"), dict) else {}
    tracks = []
    for stream in data["streams"]:
        if not isinstance(stream, dict):
            raise ValueError("ffprobe gave a track that is not an object")
        tags = stream.get("tags") if isinstance(stream.get("tags"), dict) else {}
        kind = _text(stream.get("codec_type"))
        seconds = _number(stream.get("duration"))
        if seconds is None:
            seconds = _clock(tags.get("DURATION"))
        tracks.append(
            [
                int(stream.get("index", len(tracks))),
                kind if kind in TRACK_KINDS else "other",
                _text(stream.get("codec_name")),
                _text(tags.get("language")),
                _text(tags.get("title")),
                int(stream.get("channels") or 0),
                seconds,
            ]
        )
    total = _number(container.get("duration"))
    if total is None:
        total = max((t[6] for t in tracks if t[6] is not None), default=0.0)
    return MediaProbe(
        seconds=round(total, 3),
        tracks=tuple(
            MediaTrack(*track[:6], round(total if track[6] is None else track[6], 3))
            for track in tracks
        ),
    )


def _audio_info(answer: bytes) -> tuple[float, int, int]:
    """Length, rate and channels of the first audio track of ffprobe's JSON."""
    data = json.loads(answer)
    streams = data.get("streams") if isinstance(data, dict) else None
    audio = [s for s in streams or () if isinstance(s, dict) and s.get("codec_type") == "audio"]
    if not audio:
        raise ValueError("ffprobe found no audio track in the output")
    container = data.get("format") if isinstance(data.get("format"), dict) else {}
    seconds = _number(audio[0].get("duration"))
    if seconds is None:
        seconds = _number(container.get("duration")) or 0.0
    return (
        round(seconds, 3),
        int(audio[0].get("sample_rate") or 0),
        int(audio[0].get("channels") or 0),
    )


def _tail(error: bytes) -> str:
    return error.decode("utf-8", "replace").strip()[-_ERROR_TAIL:]


def _inside(ctx: Any, path: Path) -> bool:
    return path.resolve().is_relative_to(Path(ctx.worker.root).resolve())


def _temporary(output: Path) -> Path:
    """Where an output is written before it is whole: its suffix kept last, so that a program
    that picks a format from the name picks the output's."""
    return output.with_name(f"{output.stem}.part{output.suffix}")


# -- ops -------------------------------------------------------------------------------------


def media_probe(ctx: Any, params: Any, *, run: Runner | None = None) -> None:
    run = run or run_program
    total = len(params.files)
    for done, name in enumerate(params.files):
        if ctx.cancelled:
            return
        ctx.progress(done, total)
        path = ctx.resolve(name)
        if not path.is_file():
            ctx.item_error(name, "missing_file", f"{name} does not exist")
            continue
        try:
            code, answer, error = run(probe_args(str(path)))
            if code != 0:
                ctx.item_error(name, "failed", f"ffprobe failed (exit code {code}): {_tail(error)}")
                continue
            probe = parse_probe(answer)
        except (OSError, ValueError, TypeError) as exc:
            ctx.item_error(name, "failed", f"cannot probe {name}: {type(exc).__name__}: {exc}")
            continue
        ctx.result(name, probe)
    ctx.progress(total, total)


def media_extract(ctx: Any, params: Any, *, run: Runner | None = None) -> None:
    run = run or run_program
    total = len(params.items)
    for done, item in enumerate(params.items):
        if ctx.cancelled:
            return
        ctx.progress(done, total)
        if item.kind not in EXTRACT_KINDS:
            ctx.item_error(item.id, "bad_request", f"cannot extract a track of kind {item.kind}")
            continue
        source = ctx.resolve(item.source)
        if not source.is_file():
            ctx.item_error(item.id, "missing_file", f"{item.source} does not exist")
            continue
        output = ctx.resolve(item.output)
        if not _inside(ctx, output):
            ctx.item_error(item.id, "bad_request", f"{item.output} is outside the project")
            continue
        outcome = _extract_one(item, source, output, run)
        if isinstance(outcome, str):
            ctx.item_error(item.id, "failed", outcome)
            continue
        ctx.result(item.id, outcome)
    ctx.progress(total, total)


def _extract_one(item: ExtractItem, source: Path, output: Path, run: Runner) -> Extracted | str:
    """What was extracted, or the error message."""
    output.parent.mkdir(parents=True, exist_ok=True)
    temporary = _temporary(output)
    try:
        code, _, error = run(extract_args(item, str(source), str(temporary)))
        if code != 0 or not temporary.is_file():
            return f"ffmpeg failed (exit code {code}): {_tail(error)}"
        if item.kind == "subtitle":
            os.replace(temporary, output)
            return Extracted(item.output, 0.0, 0, 0)
        code, answer, error = run(probe_args(str(temporary)))
        if code != 0:
            return f"ffprobe failed (exit code {code}): {_tail(error)}"
        seconds, rate, channels = _audio_info(answer)
        os.replace(temporary, output)
        return Extracted(item.output, seconds, rate, channels)
    except (OSError, ValueError, TypeError) as exc:
        return f"cannot extract track {item.stream}: {type(exc).__name__}: {exc}"
    finally:
        temporary.unlink(missing_ok=True)


def unjoinable(faults: list[tuple[int, str]]) -> str:
    """The message of slices that cannot be joined: ranks (from 0) and faults, no file name."""
    named = ", ".join(f"slice {rank}: {fault}" for rank, fault in faults)
    return f"cannot assemble: slices that cannot be crossfaded ({named})"


def media_assemble(
    ctx: Any, params: Any, *, read: Reader | None = None, write: Writer | None = None
) -> None:
    import numpy as np

    from fullcast.worker.media_math import crossfade_join, frame_levels, join_faults

    read = read or read_audio
    write = write or write_flac
    total = len(params.items)
    for done, item in enumerate(params.items):
        if ctx.cancelled:
            return
        ctx.progress(done, total)
        if not item.slices or len(item.slices) != len(item.starts):
            ctx.item_error(item.id, "bad_request", "one start per slice, at least one slice")
            continue
        paths = [ctx.resolve(name) for name in item.slices]
        absent = [n for n, p in zip(item.slices, paths, strict=True) if not p.is_file()]
        if absent:
            ctx.item_error(item.id, "missing_file", f"missing: {', '.join(absent)}")
            continue
        output = ctx.resolve(item.output)
        if not _inside(ctx, output):
            ctx.item_error(item.id, "bad_request", f"{item.output} is outside the project")
            continue
        temporary = output.with_name(output.name + ".part")
        try:
            pieces, rates = [], set()
            for path in paths:
                samples, rate = read(path)
                pieces.append(np.asarray(samples, dtype=np.float32))
                rates.add(int(rate))
            if len(rates) != 1:
                raise ValueError(f"the slices have different rates: {sorted(rates)}")
            (rate,) = rates
            faults = join_faults([len(p) for p in pieces], list(item.starts), rate)
            if faults:  # a jump or a silence the crossfade would leave: nothing is written
                ctx.item_error(item.id, "failed", unjoinable(faults))
                continue
            joined = crossfade_join(pieces, list(item.starts), rate)
            if item.mono and joined.ndim == 2:
                joined = joined.mean(axis=1)
            output.parent.mkdir(parents=True, exist_ok=True)
            write(temporary, joined, rate)
            os.replace(temporary, output)
            levels = frame_levels(joined, rate, SLICE_LEVEL_FRAME)
        except Exception as exc:  # noqa: BLE001 - one unreadable or unlike slice
            temporary.unlink(missing_ok=True)
            ctx.item_error(item.id, "failed", f"cannot assemble: {type(exc).__name__}: {exc}")
            continue
        ctx.result(
            item.id,
            Assembled(
                output=item.output,
                seconds=round(len(joined) / rate, 3),
                rate=rate,
                channels=int(joined.shape[1]) if joined.ndim == 2 else 1,
                frame=SLICE_LEVEL_FRAME,
                levels=tuple(round(float(v), 2) for v in levels),
            ),
        )
    ctx.progress(total, total)
