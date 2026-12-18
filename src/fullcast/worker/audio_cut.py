"""The ``cut_audio`` op: a window of a recording, for a voice reference (no GPU).

Reads any format soundfile reads (WAV, FLAC, OGG, MP3...), keeps ``start`` to ``end``,
averages the channels, fades the ends and writes a mono float WAV inside the project. Its
levels (``protocol.LEVEL_FRAME``) are measured on the audio brought to the engine's reference
loudness (``engine.refs.even_loudness``), so that the silence thresholds of the reference
checks do not depend on how loud the recording was made. A missing source fails its own
item (``missing_file``), anything else unreadable fails its own item too.
"""

from __future__ import annotations

import os
from collections.abc import Callable
from pathlib import Path
from typing import Any

from fullcast.worker.protocol import LEVEL_FRAME, CutAudio

Reader = Callable[[Path, float, "float | None"], tuple[Any, int]]


def read_window(path: Path, start: float, end: float | None) -> tuple[Any, int]:
    """Samples (frames x channels, float32) of ``path`` from ``start`` to ``end`` seconds."""
    import soundfile

    rate = int(soundfile.info(str(path)).samplerate)
    stop = None if end is None else int(round(end * rate))
    samples, rate = soundfile.read(
        str(path), start=int(round(start * rate)), stop=stop, dtype="float32", always_2d=True
    )
    return samples, int(rate)


def _evened(samples: Any, rate: int) -> Any:
    from fullcast.engine.refs import even_loudness

    return even_loudness(samples, rate)


def _faded(samples: Any, rate: int, fade_in: float, fade_out: float) -> Any:
    import numpy as np

    out = np.array(samples, dtype=np.float32)
    head = min(len(out), int(fade_in * rate))
    tail = min(len(out), int(fade_out * rate))
    if head > 0:
        out[:head] *= np.linspace(0.0, 1.0, head, dtype=np.float32)
    if tail > 0:
        out[len(out) - tail :] *= np.linspace(1.0, 0.0, tail, dtype=np.float32)
    return out


def cut_audio(
    ctx: Any,
    params: Any,
    *,
    read: Reader = read_window,
    evened: Callable[[Any, int], Any] = _evened,
) -> None:
    import numpy as np

    from fullcast.engine.wav import wav_bytes
    from fullcast.quality.signal import frame_db

    total = len(params.items)
    root = Path(ctx.worker.root).resolve()
    for done, item in enumerate(params.items):
        if ctx.cancelled:
            return
        ctx.progress(done, total)
        source = ctx.resolve(item.source)
        if not source.is_file():
            ctx.item_error(item.id, "missing_file", f"{item.source} does not exist")
            continue
        output = ctx.resolve(item.output)
        if not output.resolve().is_relative_to(root):
            ctx.item_error(item.id, "bad_request", f"{item.output} is outside the project")
            continue
        try:
            samples, rate = read(source, item.start, item.end)
            samples = np.asarray(samples, dtype=np.float32)
            channels = samples.shape[1] if samples.ndim == 2 else 1
            mono = samples.mean(axis=1) if samples.ndim == 2 else samples
            mono = _faded(mono, rate, item.fade_in, item.fade_out)
            output.parent.mkdir(parents=True, exist_ok=True)
            temporary = output.with_name(output.name + ".part")
            temporary.write_bytes(wav_bytes(mono, rate))
            os.replace(temporary, output)
            levels = frame_db(np.asarray(evened(mono, rate), dtype=np.float32), rate, LEVEL_FRAME)
        except Exception as exc:  # noqa: BLE001 - one unreadable file
            problem = f"cannot cut {item.source}: {type(exc).__name__}: {exc}"
            ctx.item_error(item.id, "failed", problem)
            continue
        ctx.result(
            item.id,
            CutAudio(
                output=item.output,
                seconds=len(mono) / rate,
                rate=int(rate),
                channels=int(channels),
                frame=LEVEL_FRAME,
                levels=tuple(round(float(v), 2) for v in levels),
            ),
        )
    ctx.progress(total, total)
