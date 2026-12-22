"""Thin adapters of the music ops to the programs and libraries they need (tests replace them).

No computation of the music lives here: each function runs one program or one library call
and gives back what it said.
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import numpy as np

FFPROBE_TIMEOUT_S = 120.0
DECODE_TIMEOUT_S = 1800.0


def ffprobe(path: Path) -> dict:
    """What ffprobe says of ``path`` (its format and streams), as parsed JSON. Raises
    ``RuntimeError`` when ffprobe fails."""
    args = ["ffprobe", "-v", "error", "-print_format", "json", "-show_format", "-show_streams",
            str(path)]  # fmt: skip
    done = subprocess.run(
        args, stdin=subprocess.DEVNULL, capture_output=True, timeout=FFPROBE_TIMEOUT_S, check=False
    )
    if done.returncode != 0:
        said = done.stderr.decode("utf-8", "replace").strip()[-400:]
        raise RuntimeError(f"ffprobe ended with code {done.returncode}: {said}")
    return json.loads(done.stdout.decode("utf-8", "replace"))


def decode(source: Path, output: Path) -> None:
    """Decode the first audio stream of ``source`` to ``output``: FLAC, 48 kHz, stereo, 16-bit
    integers, without tags. Raises ``RuntimeError`` when ffmpeg fails."""
    args = ["ffmpeg", "-nostdin", "-v", "error", "-y", "-i", str(source), "-map", "0:a:0",
            "-map_metadata", "-1", "-ar", "48000", "-ac", "2", "-sample_fmt", "s16",
            "-c:a", "flac", "-f", "flac", str(output)]  # fmt: skip
    done = subprocess.run(
        args, stdin=subprocess.DEVNULL, capture_output=True, timeout=DECODE_TIMEOUT_S, check=False
    )
    if done.returncode != 0:
        said = done.stderr.decode("utf-8", "replace").strip()[-400:]
        raise RuntimeError(f"ffmpeg ended with code {done.returncode}: {said}")


def read_pcm16(path: Path) -> np.ndarray:
    """The samples of ``path`` as 16-bit integers, shape (frames, channels), as stored."""
    import soundfile

    samples, _ = soundfile.read(str(path), dtype="int16", always_2d=True)
    return samples


def read_voice(path: Path) -> tuple[np.ndarray, int]:
    """The samples of ``path`` as mono float32 (the mean of its channels), and its rate."""
    import soundfile

    samples, rate = soundfile.read(str(path), dtype="float32", always_2d=True)
    mono = samples[:, 0] if samples.shape[1] == 1 else samples.mean(axis=1, dtype=np.float32)
    return np.ascontiguousarray(mono, dtype=np.float32), int(rate)


def write_flac16(path: Path, samples: np.ndarray, rate: int) -> None:
    """Write ``samples`` (16-bit integers, (frames, channels)) to ``path`` as a 16-bit FLAC."""
    import soundfile

    soundfile.write(str(path), samples, rate, subtype="PCM_16", format="FLAC")


def resample(samples: np.ndarray, rate: int, to_rate: int) -> np.ndarray:
    """``samples`` (mono) from ``rate`` to ``to_rate``, as float32 (soxr, very high quality)."""
    import soxr

    return np.asarray(soxr.resample(samples, rate, to_rate, quality="VHQ"), dtype=np.float32)


ONSET_RATE = 22050  # the rate the fallback beat tracker reads at


def onset_beats(path: Path) -> list[float]:
    """Beats of ``path`` in seconds by librosa's onset beat tracker: the fallback without the
    beats model, which gives no downbeats."""
    import librosa

    signal, rate = librosa.load(str(path), sr=ONSET_RATE, mono=True)
    _, beats = librosa.beat.beat_track(y=signal, sr=rate, units="time")
    return [float(t) for t in np.atleast_1d(beats)]


def onset_times(path: Path) -> list[float]:
    """The attacks of ``path`` in seconds, by librosa's onset detection."""
    import librosa

    signal, rate = librosa.load(str(path), sr=ONSET_RATE, mono=True)
    found = librosa.onset.onset_detect(y=signal, sr=rate, units="time")
    return [float(t) for t in np.atleast_1d(found)]


CENS_HOP = 11025  # samples at ONSET_RATE between two frames of the CENS chroma


def chroma_cens(path: Path) -> np.ndarray:
    """librosa's CENS chroma of ``path`` (12 rows), two frames a second."""
    import librosa

    signal, rate = librosa.load(str(path), sr=ONSET_RATE, mono=True)
    return np.asarray(librosa.feature.chroma_cens(y=signal, sr=rate, hop_length=CENS_HOP))


def read_mono(path: Path, rate: int = 11025, seconds: float | None = None) -> np.ndarray:
    """The first audio stream of ``path`` (any file ffmpeg reads, a video too) as mono float32
    at ``rate``, without going through the canonical decoding; only its first ``seconds`` when
    given. Raises ``RuntimeError`` when ffmpeg fails."""
    limit = [] if seconds is None else ["-t", f"{seconds:g}"]
    args = ["ffmpeg", "-nostdin", "-v", "error", "-i", str(path), "-map", "0:a:0",
            "-ac", "1", "-ar", str(rate), *limit, "-f", "f32le", "-"]  # fmt: skip
    done = subprocess.run(
        args, stdin=subprocess.DEVNULL, capture_output=True, timeout=DECODE_TIMEOUT_S, check=False
    )
    if done.returncode != 0:
        said = done.stderr.decode("utf-8", "replace").strip()[-400:]
        raise RuntimeError(f"ffmpeg ended with code {done.returncode}: {said}")
    return np.frombuffer(done.stdout, dtype="<f4").astype(np.float32)


def chroma_cqt(mono: np.ndarray, rate: int, hop: int) -> np.ndarray:
    """librosa's constant-Q chroma of ``mono``: 12 rows, one column every ``hop`` samples."""
    import librosa

    return np.asarray(librosa.feature.chroma_cqt(y=mono, sr=rate, hop_length=hop))
