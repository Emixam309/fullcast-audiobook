"""Smoke test of the engine image: synthesize sentences with VoxCPM2 (nano-vllm-voxcpm), with and
without a LoRA, check them with Whisper and print a JSON report.

Runs inside the engine image, for example:

    docker run --rm --gpus all -v fullcast-models:/models -v "$PWD/data:/data" \\
        fullcast-engine:dev python /opt/fullcast/smoke_test.py --reference /data/ref.wav \\
        --transcript-file /data/ref.txt --lora /data/lora --output-dir /data/out

Exit status: 0 when every generated sentence is transcribed close enough to its text, 1 otherwise.
Heavy libraries are imported inside functions, so the pure helpers can be tested on the host.
"""

from __future__ import annotations

import argparse
import asyncio
import difflib
import hashlib
import json
import os
import subprocess
import sys
import threading
import time
import unicodedata
from dataclasses import asdict, dataclass
from pathlib import Path

# Process-wide settings, set before torch is imported. Spawned engine processes inherit them.
RUNTIME_ENV = {
    # One inductor compile worker: the default (one per core) saturated a 24-thread desktop.
    "TORCHINDUCTOR_COMPILE_THREADS": "1",
    # No torch.compile: with references of many different lengths the audio decoder recompiled
    # for each new shape (9 chunks in 4 minutes, host RAM nearly exhausted).
    "TORCH_COMPILE_DISABLE": "1",
    # Chunks of very different lengths fragmented the CUDA cache, which kept growing
    # (15.1 GB instead of 14.4 GB over 64 varied sentences).
    "PYTORCH_CUDA_ALLOC_CONF": "expandable_segments:True",
}
# Assigned, not defaulted: settings come from options, never from the caller's environment.
os.environ.update(RUNTIME_ENV)

sys.path.insert(0, str(Path(__file__).resolve().parent))
import pinned_models  # noqa: E402

DEFAULT_TEXT = "The lighthouse keeper counted seven ships before the fog rolled in."
REFERENCE_LOUDNESS_LUFS = -22.0
# The model continues the last sound of its reference: a reference that stops mid-sound gives
# a stray noise at the start of every take. A short silence after the reference avoids it.
REFERENCE_TAIL_SILENCE_S = 0.4
# Peaks above this level after loudness normalization are rounded by a soft limiter.
LIMITER_THRESHOLD = 0.8


@dataclass(frozen=True)
class EngineSettings:
    """Engine sizing for a 16 GB card shared with a desktop session."""

    # 0.75 overflowed into "shared GPU memory" (host RAM) once Whisper and the desktop were
    # counted, and generation crawled; 0.6 leaves room for them.
    gpu_memory_utilization: float = 0.6
    # With the defaults (16384 / 4096) the warmup peak at 0.6 left nothing for the KV cache.
    # Our sequences (reference up to 60 s + a few hundred characters) fit in these.
    max_num_batched_tokens: int = 8192
    max_model_len: int = 3072
    # 16 then 8 concurrent sequences ran out of KV cache with long references: endless
    # evictions, GPU at 100 % and no output for 20 minutes. 6 is stable; 4 is ~25 % slower.
    max_num_seqs: int = 6


@dataclass(frozen=True)
class EncoderSettings:
    """A separate, tiny engine that only encodes reference audio into latents.

    Encoding a 30-60 s reference needs several GB of working memory. Inside the generation
    engine (KV cache already reserved) three or four references were enough to spill into
    host RAM, so references are encoded first by this engine, which is stopped afterwards.
    """

    kv_cache_blocks: int = 64
    max_num_seqs: int = 1
    max_num_batched_tokens: int = 4096
    max_model_len: int = 4096
    # 0.9 overflowed when the desktop already held part of the card.
    gpu_memory_utilization: float = 0.6


def normalize_words(text: str) -> list[str]:
    """Lower-case words, accents kept, punctuation dropped, apostrophes and hyphens split."""
    text = unicodedata.normalize("NFC", text.lower().replace("’", "'"))
    return "".join(c if c.isalnum() else " " for c in text).split()


def text_similarity(expected: str, heard: str) -> float:
    """Word-level similarity between the text sent and the transcript (0 to 1)."""
    a, b = normalize_words(expected), normalize_words(heard)
    if not a and not b:
        return 1.0
    return difflib.SequenceMatcher(None, a, b, autojunk=False).ratio()


ORDERS = ("interleaved", "lora-first", "lora-only")


def take_plan(texts: list[str], with_lora: bool, order: str) -> list[tuple[int, str, str | None]]:
    """(sentence index, text, LoRA name or None) for each take, in generation order."""
    base = [(i, t, None) for i, t in enumerate(texts)]
    if not with_lora:
        return base
    lora = [(i, t, "voice") for i, t in enumerate(texts)]
    if order == "lora-only":
        return lora
    if order == "lora-first":
        return lora + base
    return [take for pair in zip(base, lora, strict=True) for take in pair]


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Engine image smoke test.")
    p.add_argument("--reference", required=True, type=Path, help="reference voice (wav)")
    tr = p.add_mutually_exclusive_group(required=True)
    tr.add_argument("--transcript", help="exact words spoken in the reference")
    tr.add_argument("--transcript-file", type=Path, help="file holding the transcript")
    p.add_argument("--lora", type=Path, help="LoRA checkpoint directory (adds a LoRA take)")
    p.add_argument("--text", action="append", help="sentence to say (repeatable)")
    p.add_argument("--language", default="en", help="language code for Whisper")
    p.add_argument("--steps", type=int, default=10, help="diffusion steps")
    p.add_argument("--seed", type=int, default=42)
    p.add_argument("--cfg", type=float, default=2.0, help="classifier-free guidance value")
    p.add_argument("--output-dir", required=True, type=Path)
    p.add_argument("--latents", type=Path, help="reference latents file (reused if present)")
    p.add_argument("--min-similarity", type=float, default=0.9)
    p.add_argument(
        "--order",
        choices=ORDERS,
        default="interleaved",
        help="take order when a LoRA is given: per sentence base then LoRA, all LoRA takes "
        "first, or LoRA takes only",
    )
    p.add_argument("--model-cache", type=Path, default=pinned_models.DEFAULT_CACHE)
    p.add_argument("--voxcpm-dir", help="local VoxCPM2 directory instead of the cache")
    p.add_argument("--whisper-dir", help="local faster-whisper directory instead of the cache")
    p.add_argument("--ecapa-dir", help="local ECAPA directory instead of the cache")
    p.add_argument("--no-speaker-similarity", action="store_true")
    d = EngineSettings()
    p.add_argument("--gpu-memory-utilization", type=float, default=d.gpu_memory_utilization)
    p.add_argument("--max-num-seqs", type=int, default=d.max_num_seqs)
    p.add_argument("--max-num-batched-tokens", type=int, default=d.max_num_batched_tokens)
    p.add_argument("--max-model-len", type=int, default=d.max_model_len)
    return p


def engine_settings(args: argparse.Namespace) -> EngineSettings:
    return EngineSettings(
        gpu_memory_utilization=args.gpu_memory_utilization,
        max_num_batched_tokens=args.max_num_batched_tokens,
        max_model_len=args.max_model_len,
        max_num_seqs=args.max_num_seqs,
    )


class VramSampler:
    """Device-wide used memory (MiB) sampled with nvidia-smi.

    The engine runs in a spawned child process, so torch statistics of this process miss it.
    """

    def __init__(self, interval_s: float = 0.25):
        self.interval_s = interval_s
        self.baseline_mib = self._read()
        self.peak_mib = self.baseline_mib
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True)

    @staticmethod
    def _read() -> int:
        out = subprocess.run(
            ["nvidia-smi", "--query-gpu=memory.used", "--format=csv,noheader,nounits", "-i", "0"],
            capture_output=True,
            text=True,
            check=True,
        ).stdout
        return int(out.strip().splitlines()[0])

    def _run(self) -> None:
        while not self._stop.wait(self.interval_s):
            self.peak_mib = max(self.peak_mib, self._read())

    def __enter__(self) -> VramSampler:
        self._thread.start()
        return self

    def __exit__(self, *exc: object) -> None:
        self._stop.set()
        self._thread.join()


def prepare_reference(path: Path, out_dir: Path) -> tuple[Path, int]:
    """Mono, loudness-normalized reference with a short trailing silence."""
    import numpy as np
    import pyloudnorm
    import soundfile as sf

    wav, sr = sf.read(str(path), dtype="float32", always_2d=True)
    wav = wav.mean(axis=1)
    loudness = pyloudnorm.Meter(sr).integrated_loudness(wav)
    if np.isfinite(loudness):
        wav = pyloudnorm.normalize.loudness(wav, loudness, REFERENCE_LOUDNESS_LUFS)
        a = np.abs(wav)
        high = a > LIMITER_THRESHOLD
        t = LIMITER_THRESHOLD
        wav[high] = np.sign(wav[high]) * (t + (1 - t) * np.tanh((a[high] - t) / (1 - t)))
    wav = np.concatenate([wav, np.zeros(int(REFERENCE_TAIL_SILENCE_S * sr), dtype=wav.dtype)])
    out = out_dir / "reference_prepared.wav"
    sf.write(str(out), wav.astype(np.float32), sr)
    return out, sr


def lora_config_from_dir(lora_dir: Path, max_loras: int = 1):
    from nanovllm_voxcpm.models.voxcpm2.config import LoRAConfig

    c = json.loads((lora_dir / "lora_config.json").read_text(encoding="utf-8"))["lora_config"]
    return LoRAConfig(
        enable_lm=c["enable_lm"],
        enable_dit=c["enable_dit"],
        enable_proj=c["enable_proj"],
        max_loras=max_loras,
        max_lora_rank=c["r"],
        target_modules_lm=c["target_modules_lm"],
        target_modules_dit=c["target_modules_dit"],
        target_proj_modules=c["target_proj_modules"],
    )


async def encode_reference(voxcpm_dir: str, wav_path: Path) -> bytes:
    from nanovllm_voxcpm import VoxCPM

    s = EncoderSettings()
    # The engine reads this variable once, while sizing its KV cache.
    os.environ["NANOVLLM_SERVERPOOL_NUM_KVCACHE_BLOCKS"] = str(s.kv_cache_blocks)
    try:
        encoder = VoxCPM.from_pretrained(
            model=voxcpm_dir,
            max_num_seqs=s.max_num_seqs,
            max_num_batched_tokens=s.max_num_batched_tokens,
            max_model_len=s.max_model_len,
            gpu_memory_utilization=s.gpu_memory_utilization,
            devices=[0],
        )
        try:
            await encoder.wait_for_ready()
            return await encoder.encode_latents(wav_path.read_bytes(), "wav")
        finally:
            await encoder.stop()
    finally:
        del os.environ["NANOVLLM_SERVERPOOL_NUM_KVCACHE_BLOCKS"]


async def reference_latents(voxcpm_dir: str, wav_path: Path, cache: Path | None) -> bytes:
    if cache is not None and cache.exists():
        return cache.read_bytes()
    latents = await encode_reference(voxcpm_dir, wav_path)
    if cache is not None:
        cache.parent.mkdir(parents=True, exist_ok=True)
        tmp = cache.with_suffix(cache.suffix + ".part")
        tmp.write_bytes(latents)
        tmp.replace(cache)
    return latents


async def synthesize(args, voxcpm_dir: str, latents: bytes, prompt_text: str, timings: dict):
    """Generate every (text, LoRA or not) take, one request at a time (deterministic batches)."""
    import numpy as np
    from nanovllm_voxcpm import VoxCPM

    s = engine_settings(args)
    extra = {"lora_config": lora_config_from_dir(args.lora)} if args.lora else {}
    t0 = time.perf_counter()
    server = VoxCPM.from_pretrained(
        model=voxcpm_dir,
        inference_timesteps=args.steps,
        max_num_seqs=s.max_num_seqs,
        gpu_memory_utilization=s.gpu_memory_utilization,
        max_num_batched_tokens=s.max_num_batched_tokens,
        max_model_len=s.max_model_len,
        devices=[0],
        **extra,
    )
    takes = []
    try:
        await server.wait_for_ready()
        timings["engine_start_s"] = round(time.perf_counter() - t0, 2)
        info = await server.get_model_info()
        sr = int(info["output_sample_rate"])
        if args.lora:
            await server.register_lora("voice", str(args.lora))
        for i, text, lora in take_plan(args.text, bool(args.lora), args.order):
            t1 = time.perf_counter()
            chunks = [
                c
                async for c in server.generate(
                    target_text=text,
                    prompt_latents=latents,
                    prompt_text=prompt_text,
                    cfg_value=args.cfg,
                    lora_name=lora,
                    seed=args.seed,
                )
            ]
            wav = np.concatenate(chunks).astype(np.float32) if chunks else np.zeros(0, np.float32)
            takes.append(
                {
                    "index": i,
                    "lora": lora is not None,
                    "text": text,
                    "wav": wav,
                    "generate_s": round(time.perf_counter() - t1, 2),
                }
            )
    finally:
        await server.stop()
    return takes, sr


def transcribe(takes, sr: int, whisper_dir: str, language: str) -> None:
    import librosa
    from faster_whisper import WhisperModel

    model = WhisperModel(whisper_dir, device="cuda", compute_type="float16")
    for take in takes:
        audio = librosa.resample(take["wav"], orig_sr=sr, target_sr=16000)  # Whisper wants 16 kHz
        segments, _ = model.transcribe(audio, language=language, beam_size=5)
        take["transcript"] = " ".join(seg.text.strip() for seg in segments).strip()
        take["text_similarity"] = round(text_similarity(take["text"], take["transcript"]), 3)
    del model


def speaker_similarity(takes, sr: int, reference: Path, ecapa_dir: str, work_dir: Path) -> None:
    import librosa
    import torch
    from speechbrain.inference.speaker import EncoderClassifier

    model = EncoderClassifier.from_hparams(
        source=ecapa_dir,
        savedir=str(work_dir / "ecapa"),
        run_opts={"device": "cuda"},
        # hyperparams.yaml points its checkpoints at the Hub repository; use the local copy.
        overrides={"pretrained_path": ecapa_dir},
    )

    def embed(wav):
        x = torch.from_numpy(wav).float().unsqueeze(0).cuda()
        return model.encode_batch(x).squeeze().float()

    ref, _ = librosa.load(str(reference), sr=16000, mono=True)
    ref_emb = embed(ref)
    for take in takes:
        emb = embed(librosa.resample(take["wav"], orig_sr=sr, target_sr=16000))
        take["speaker_similarity"] = round(
            float(torch.nn.functional.cosine_similarity(ref_emb, emb, dim=0)), 3
        )


def take_name(take: dict) -> str:
    return f"take{take['index'] + 1:02d}_{'lora' if take['lora'] else 'base'}.wav"


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    args.text = args.text or [DEFAULT_TEXT]
    args.output_dir.mkdir(parents=True, exist_ok=True)
    prompt_text = (
        args.transcript
        if args.transcript is not None
        else args.transcript_file.read_text(encoding="utf-8")
    ).strip()
    timings: dict[str, float] = {}

    import soundfile as sf

    t0 = time.perf_counter()
    voxcpm_dir = pinned_models.resolve("voxcpm2", args.model_cache, args.voxcpm_dir)
    whisper_dir = pinned_models.resolve("whisper", args.model_cache, args.whisper_dir)
    ecapa_dir = None
    if not args.no_speaker_similarity:
        ecapa_dir = pinned_models.resolve("ecapa", args.model_cache, args.ecapa_dir)
    timings["models_resolve_s"] = round(time.perf_counter() - t0, 2)

    with VramSampler() as vram:
        prepared, _ = prepare_reference(args.reference, args.output_dir)
        t0 = time.perf_counter()
        latents = asyncio.run(reference_latents(voxcpm_dir, prepared, args.latents))
        timings["reference_latents_s"] = round(time.perf_counter() - t0, 2)
        takes, sr = asyncio.run(synthesize(args, voxcpm_dir, latents, prompt_text, timings))
        for take in takes:  # written before the checks, so a failing check keeps the audio
            sf.write(str(args.output_dir / take_name(take)), take["wav"], sr)
        t0 = time.perf_counter()
        transcribe(takes, sr, whisper_dir, args.language)
        timings["whisper_s"] = round(time.perf_counter() - t0, 2)
        if ecapa_dir is not None:
            t0 = time.perf_counter()
            speaker_similarity(takes, sr, prepared, ecapa_dir, args.output_dir)
            timings["speaker_similarity_s"] = round(time.perf_counter() - t0, 2)

    failed = [t for t in takes if t["text_similarity"] < args.min_similarity]
    report = {
        "ok": not failed,
        "steps": args.steps,
        "order": args.order,
        "seed": args.seed,
        "cfg": args.cfg,
        "sample_rate": sr,
        "engine": asdict(engine_settings(args)),
        "reference_latents_sha256": hashlib.sha256(latents).hexdigest(),
        "timings": timings,
        "vram_mib": {"baseline": vram.baseline_mib, "peak": vram.peak_mib},
        "takes": [
            {
                "file": take_name(t),
                "lora": t["lora"],
                "text": t["text"],
                "transcript": t["transcript"],
                "duration_s": round(len(t["wav"]) / sr, 3),
                "text_similarity": t["text_similarity"],
                "speaker_similarity": t.get("speaker_similarity"),
                "generate_s": t["generate_s"],
            }
            for t in takes
        ],
    }
    text = json.dumps(report, ensure_ascii=False, indent=2)
    (args.output_dir / "report.json").write_text(text, encoding="utf-8")
    print(text)
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
