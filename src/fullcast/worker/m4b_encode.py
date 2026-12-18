"""The ``encode_m4b`` op: the chapters of a volume as one m4b, with ffmpeg (no GPU).

ffmpeg exists only in the engine image, so the book is encoded there, by the worker. Two
passes over the chapters, put end to end through ffmpeg's concat list with ``gap`` seconds
of silence between two:

1. the integrated loudness of the whole book (``ebur128``, read from ffmpeg's summary);
2. the encoding: the gain that brings the book to ``loudness`` LUFS, a limiter keeping the
   sample peaks under ``peak`` minus 0.5 dB (a margin for true peaks), mono AAC, the tags and
   chapters from an ffmetadata file, the cover as an attached picture (a JPEG copied, any
   other picture made a JPEG), muxed as ``ipod`` (m4b) whatever the output's name.

Both passes report their progress (``-progress pipe:1``) at least every few seconds: the
host takes a long silence as a stall. A cancel kills ffmpeg at once and gives no result (the
item is asked again later). The concat list, the silence and the metadata file (chapter
titles: story text) live in ``work``, removed in every case. Standard library only.
"""

from __future__ import annotations

import contextlib
import os
import re
import shutil
import subprocess
import threading
import time
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

from fullcast.worker.protocol import ChapterMark, Encoded, EncodeItem, MetaTag

FFMPEG = "ffmpeg"
PROGRESS_EVERY = 5.0  # seconds between two progress messages at most
LIMIT_MARGIN_DB = 0.5  # under the peak asked, for the true peaks the sample limiter misses
_LOUDNESS_RE = re.compile(r"I:\s+(-?[\d.]+|-inf) LUFS")

Runner = Callable[[Sequence[str], Callable[[float], None], Callable[[], bool]], tuple[Any, str]]


def _escape(value: str) -> str:
    """A value of an ffmetadata file: ``=``, ``;``, ``#``, ``\\`` and newlines escaped."""
    out = value.replace("\\", "\\\\")
    for char in "=;#\n":
        out = out.replace(char, "\\" + char)
    return out


def metadata_text(tags: Sequence[MetaTag], chapters: Sequence[ChapterMark]) -> str:
    lines = [";FFMETADATA1"]
    lines += [f"{_escape(t.key)}={_escape(t.value)}" for t in tags]
    for mark in chapters:
        lines += ["[CHAPTER]", "TIMEBASE=1/1000", f"START={mark.start_ms}",
                  f"END={mark.end_ms}", f"title={_escape(mark.title)}"]  # fmt: skip
    return "\n".join(lines) + "\n"


def _concat_line(path: Path) -> str:
    return "file '" + path.as_posix().replace("'", "'\\''") + "'"


def measure_args(inputs_list: str) -> list[str]:
    return [FFMPEG, "-hide_banner", "-nostdin", "-nostats", "-progress", "pipe:1",
            "-f", "concat", "-safe", "0", "-i", inputs_list,
            # frames logged at verbose level stay out of the error output (4.4 has no quiet)
            "-af", "ebur128=framelog=verbose", "-f", "null", "-"]  # fmt: skip


def encode_args(
    item: EncodeItem,
    inputs_list: str,
    metadata: str,
    cover: str | None,
    output: str,
    *,
    gain_db: float,
) -> list[str]:
    limit = 10 ** ((item.peak - LIMIT_MARGIN_DB) / 20)
    args = [FFMPEG, "-hide_banner", "-nostdin", "-nostats", "-v", "error", "-y",
            "-progress", "pipe:1",
            "-f", "concat", "-safe", "0", "-i", inputs_list,
            "-f", "ffmetadata", "-i", metadata]  # fmt: skip
    if cover is not None:
        args += ["-i", cover, "-map", "0:a", "-map", "2:v"]
        copy = Path(cover).suffix.lower() in (".jpg", ".jpeg")
        args += ["-c:v", "copy" if copy else "mjpeg", "-disposition:v:0", "attached_pic"]
    else:
        args += ["-map", "0:a"]
    args += ["-map_metadata", "1", "-map_chapters", "1",
             "-af", f"volume={gain_db:.3f}dB,alimiter=limit={limit:.4f}:level=false",
             "-c:a", "aac", "-b:a", f"{item.bitrate_k}k", "-ac", "1"]  # fmt: skip
    if item.language:
        args += ["-metadata:s:a:0", f"language={item.language}"]
    return args + ["-movflags", "+faststart", "-f", "ipod", output]


def integrated_loudness(text: str) -> float | None:
    """The last integrated loudness of an ``ebur128`` summary; None when there is none."""
    found = _LOUDNESS_RE.findall(text)
    if not found:
        return None
    return float("-inf") if found[-1] == "-inf" else float(found[-1])


def run_ffmpeg(
    args: Sequence[str], on_progress: Callable[[float], None], cancelled: Callable[[], bool]
) -> tuple[int | None, str]:
    """Run ffmpeg; ``on_progress`` gets the seconds encoded so far. Returns the exit code and
    the end of its error output, or (None, ...) when ``cancelled`` (ffmpeg is then killed)."""
    proc = subprocess.Popen(
        list(args), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE
    )
    errors: list[bytes] = []

    def drain_errors() -> None:
        assert proc.stderr is not None
        for line in proc.stderr:
            errors.append(line)
            del errors[:-200]

    def read_progress() -> None:
        assert proc.stdout is not None
        for raw in proc.stdout:
            key, _, value = raw.decode("utf-8", "replace").strip().partition("=")
            if key in ("out_time_us", "out_time_ms") and value.lstrip("-").isdigit():
                # ffmpeg 4.4 gives microseconds under both names
                on_progress(max(0, int(value)) / 1e6)

    threads = [threading.Thread(target=f, daemon=True) for f in (drain_errors, read_progress)]
    for thread in threads:
        thread.start()
    while proc.poll() is None:
        if cancelled():
            proc.kill()
            proc.wait()
            return None, ""
        time.sleep(0.1)
    for thread in threads:
        thread.join(5)
    return proc.returncode, b"".join(errors).decode("utf-8", "replace")[-2000:]


def _silence(path: Path, seconds: float, rate: int) -> None:
    from fullcast.engine.wav import wav_header

    count = int(round(seconds * rate))
    path.write_bytes(wav_header(count, rate) + b"\0" * (4 * count))


def _tail(text: str) -> str:
    return "\n".join(text.strip().splitlines()[-10:])


def encode_m4b(ctx: Any, params: Any, *, run: Runner = run_ffmpeg) -> None:
    from fullcast.engine.wav import info

    root = Path(ctx.worker.root).resolve()
    total = len(params.items)
    for done, item in enumerate(params.items):
        if ctx.cancelled:
            return
        ctx.progress(done, total)
        output, work = ctx.resolve(item.output), ctx.resolve(item.work)
        if not all(p.resolve().is_relative_to(root) for p in (output, work)):
            ctx.item_error(item.id, "bad_request", "the output and work folder must be "
                           "inside the project")  # fmt: skip
            continue
        inputs = [ctx.resolve(name) for name in item.inputs]
        cover = None if item.cover is None else ctx.resolve(item.cover)
        absent = [n for n, p in zip(item.inputs, inputs, strict=True) if not p.is_file()]
        if cover is not None and not cover.is_file():
            absent.append(item.cover or "")
        if absent or not inputs:
            ctx.item_error(item.id, "missing_file", f"missing: {', '.join(absent) or 'inputs'}")
            continue
        outcome = _encode_one(ctx, item, inputs, cover, output, work, run, info)
        if outcome is None:
            return  # cancelled: no result, the host asks again
        if isinstance(outcome, str):
            ctx.item_error(item.id, "failed", outcome)
            continue
        ctx.result(item.id, outcome)
    ctx.progress(total, total)


def _encode_one(
    ctx: Any,
    item: EncodeItem,
    inputs: list[Path],
    cover: Path | None,
    output: Path,
    work: Path,
    run: Runner,
    info: Any,
) -> Encoded | str | None:
    """The encoded book, an error message, or None when cancelled."""
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True)
    output.parent.mkdir(parents=True, exist_ok=True)
    last = [time.monotonic()]
    total_s = max(1, round(item.chapters[-1].end_ms / 1000)) if item.chapters else 1

    def progress(seconds: float) -> None:
        now = time.monotonic()
        if now - last[0] >= PROGRESS_EVERY:
            last[0] = now
            ctx.progress(min(int(seconds), total_s), total_s)

    try:
        rate, _ = info(inputs[0])
        gap = work / "gap.wav"
        _silence(gap, item.gap, rate)
        listed = []
        for index, path in enumerate(inputs):
            if index:
                listed.append(_concat_line(gap))
            listed.append(_concat_line(path))
        inputs_list = work / "inputs.txt"
        inputs_list.write_text("ffconcat version 1.0\n" + "\n".join(listed) + "\n", "utf-8")
        metadata = work / "metadata.txt"
        metadata.write_text(metadata_text(item.tags, item.chapters), encoding="utf-8")
        code, errors = run(measure_args(str(inputs_list)), progress, lambda: ctx.cancelled)
        if code is None:
            return None
        measured = integrated_loudness(errors) if code == 0 else None
        if code != 0 or measured is None:
            return f"the loudness measure failed (exit code {code}): {_tail(errors)}"
        gain = 0.0 if measured == float("-inf") else item.loudness - measured
        picture = None if cover is None else str(cover)
        args = encode_args(
            item, str(inputs_list), str(metadata), picture, str(output), gain_db=gain
        )
        code, errors = run(args, progress, lambda: ctx.cancelled)
        if code is None:
            output.unlink(missing_ok=True)
            return None
        if code != 0 or not output.is_file():
            output.unlink(missing_ok=True)
            return f"ffmpeg failed (exit code {code}): {_tail(errors)}"
        seconds = item.chapters[-1].end_ms / 1000 if item.chapters else 0.0
        return Encoded(item.output, seconds, output.stat().st_size,
                       round(measured, 2) if measured != float("-inf") else -99.0,
                       round(gain, 2))  # fmt: skip
    finally:
        with contextlib.suppress(OSError):
            shutil.rmtree(work)
        if os.path.isdir(work):  # pragma: no cover - a file still open on Windows
            shutil.rmtree(work, ignore_errors=True)
