"""Compare the wav files of two directories, file by file (same names).

For each pair: durations, whether the samples are bit-identical, the largest sample
difference, and a log-mel spectral distance (mean absolute dB difference over the common
length). Prints JSON. Runs on CPU; needs numpy, soundfile and librosa (all in the image).

    python compare_takes.py DIR_A DIR_B [--json OUT]
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path


def compare_pair(a_path: Path, b_path: Path) -> dict:
    import librosa
    import numpy as np
    import soundfile as sf

    a, sr_a = sf.read(str(a_path), dtype="float32")
    b, sr_b = sf.read(str(b_path), dtype="float32")
    if sr_a != sr_b:
        raise ValueError(f"sample rates differ: {a_path} {sr_a} vs {b_path} {sr_b}")
    n = min(len(a), len(b))
    if n == 0:  # an empty take: nothing to compare sample by sample
        return {
            "file": a_path.name,
            "duration_a_s": round(len(a) / sr_a, 3),
            "duration_b_s": round(len(b) / sr_b, 3),
            "identical": len(a) == len(b),
            "max_abs_diff": None,
            "logmel_mean_abs_db": None,
        }
    result = {
        "file": a_path.name,
        "duration_a_s": round(len(a) / sr_a, 3),
        "duration_b_s": round(len(b) / sr_b, 3),
        "identical": len(a) == len(b) and bool(np.array_equal(a, b)),
        "max_abs_diff": round(float(np.max(np.abs(a[:n] - b[:n]))), 6),
    }

    def logmel(x):
        mel = librosa.feature.melspectrogram(
            y=x[:n], sr=sr_a, n_fft=1024, hop_length=256, n_mels=80
        )
        return librosa.power_to_db(mel, ref=1.0, amin=1e-10, top_db=None)

    result["logmel_mean_abs_db"] = round(float(np.mean(np.abs(logmel(a) - logmel(b)))), 3)
    return result


def compare_dirs(dir_a: Path, dir_b: Path) -> list[dict]:
    names = sorted(p.name for p in dir_a.glob("*.wav") if (dir_b / p.name).exists())
    return [compare_pair(dir_a / name, dir_b / name) for name in names]


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Compare same-named wav files of two directories.")
    p.add_argument("dir_a", type=Path)
    p.add_argument("dir_b", type=Path)
    p.add_argument("--json", type=Path, help="also write the result to this file")
    args = p.parse_args(argv)
    results = compare_dirs(args.dir_a, args.dir_b)
    text = json.dumps({"a": str(args.dir_a), "b": str(args.dir_b), "pairs": results}, indent=2)
    if args.json:
        args.json.write_text(text, encoding="utf-8")
    print(text)
    return 0 if results else 1


if __name__ == "__main__":
    sys.exit(main())
