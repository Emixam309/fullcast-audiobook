"""Transcribe existing takes and score them against their text and a reference voice.

Takes are wav files named ``takeNN_*.wav``; NN selects the sentence among the ``--text``
values (1-based). Prints JSON with transcript, text similarity, speaker similarity and
duration per file. Not part of the engine image: mount ``docker/`` to run it.

    python score_takes.py --reference ref.wav --text "..." --text "..." --language fr \\
        --whisper-dir ... --ecapa-dir ... runs/*/round*/take*_lora.wav
"""

from __future__ import annotations

import argparse
import glob
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))  # docker/
import pinned_models  # noqa: E402
import smoke_test  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("wavs", nargs="+", help="wav files or glob patterns")
    p.add_argument("--reference", required=True, type=Path, help="prepared reference wav")
    p.add_argument("--text", action="append", required=True)
    p.add_argument("--language", default="en")
    p.add_argument("--model-cache", type=Path, default=pinned_models.DEFAULT_CACHE)
    p.add_argument("--whisper-dir")
    p.add_argument("--ecapa-dir")
    p.add_argument("--work-dir", type=Path, default=Path("/tmp/score_takes"))
    p.add_argument("--json", type=Path)
    args = p.parse_args(argv)

    import librosa
    import soundfile as sf

    paths = sorted({f for pattern in args.wavs for f in glob.glob(pattern)})
    takes, sr = [], None
    for path in paths:
        m = re.match(r"take(\d+)_", Path(path).name)
        if not m:
            continue
        wav, file_sr = sf.read(path, dtype="float32")
        if sr is None:
            sr = file_sr
        elif file_sr != sr:
            wav = librosa.resample(wav, orig_sr=file_sr, target_sr=sr)
        takes.append({"path": path, "text": args.text[int(m.group(1)) - 1], "wav": wav})
    if not takes:
        print("no takes found", file=sys.stderr)
        return 1
    whisper = pinned_models.resolve("whisper", args.model_cache, args.whisper_dir)
    ecapa = pinned_models.resolve("ecapa", args.model_cache, args.ecapa_dir)
    args.work_dir.mkdir(parents=True, exist_ok=True)
    smoke_test.transcribe(takes, sr, whisper, args.language)
    smoke_test.speaker_similarity(takes, sr, args.reference, ecapa, args.work_dir)
    out = [
        {
            "file": t["path"],
            "duration_s": round(len(t["wav"]) / sr, 3),
            "transcript": t["transcript"],
            "text_similarity": t["text_similarity"],
            "speaker_similarity": t["speaker_similarity"],
        }
        for t in takes
    ]
    text = json.dumps(out, ensure_ascii=False, indent=2)
    if args.json:
        args.json.write_text(text, encoding="utf-8")
    print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
