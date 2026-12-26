"""VoxCPM2 served by nano-vllm-voxcpm: the only module that imports the engine.

Runs in the worker, in the engine image. The engine runs in its own process (spawned by
nano-vllm); this module drives it from one asyncio loop on a thread of its own, and hands
out each take as a ``concurrent.futures.Future``, so that the worker judges takes while the
engine keeps generating.

Every setting below comes from the tool this one replaces, where each avoided a measured
crash, stall or leak; the comment on each names it.
"""

from __future__ import annotations

import asyncio
import json
import os
import threading
from collections.abc import Callable, Sequence
from concurrent.futures import Future
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from fullcast.engine.settings import (
    ENGINE_IDENTITY,
    ENGINE_MODEL_REVISION,
    ENGINE_PACKAGE,
    ENGINE_PACKAGE_VERSION,
    ENGINE_PATCHES,
    file_sha,
)

# Process-wide settings, set in the worker before the engine starts (the engine's process
# inherits them). Never read from the user's environment: assigned, not defaulted.
RUNTIME_ENV = {
    # One inductor compile worker: the default (one per core) saturated a 24-thread desktop.
    "TORCHINDUCTOR_COMPILE_THREADS": "1",
    # No torch.compile: with references of many lengths the audio decoder recompiled for
    # each new shape (9 takes in 4 minutes, host memory nearly exhausted; 17 a minute
    # without).
    "TORCH_COMPILE_DISABLE": "1",
    # Takes of very different lengths fragmented the CUDA cache, which kept growing (15.1 GB
    # instead of 14.4 GB over 64 varied sentences).
    "PYTORCH_CUDA_ALLOC_CONF": "expandable_segments:True",
}

# In the engine image, or where the Windows engine says (``fullcast.worker.native``).
IMAGE_DIR = Path(os.environ.get("FULLCAST_ENGINE_FILES") or "/opt/fullcast")
# The engine reads this while sizing its KV cache: set for the reference encoder only.
KV_BLOCKS_VARIABLE = "NANOVLLM_SERVERPOOL_NUM_KVCACHE_BLOCKS"


@dataclass(frozen=True)
class GenerationSettings:
    """The synthesis engine, for a 16 GB card shared with a desktop and Whisper."""

    # 0.75 overflowed into "shared GPU memory" (host RAM) once Whisper and the desktop were
    # counted, and generation crawled; 0.6 leaves room for them.
    gpu_memory_utilization: float = 0.6
    # With the defaults (16384 / 4096) the warmup peak at 0.6 left nothing for the KV cache.
    # Our sequences (reference up to 60 s + a few hundred characters) fit in these.
    max_num_batched_tokens: int = 8192
    max_model_len: int = 3072
    # Sequences at a time come from the request (``[engine] max_sequences``, 6): 16 then 8
    # ran out of KV cache with long references (endless evictions, GPU at 100 % and no
    # output for 20 minutes); 4 is about 25 % slower.


@dataclass(frozen=True)
class EncoderSettings:
    """A separate, tiny engine that only encodes references into latents.

    Encoding a 30-60 s reference needs several GB of working memory. Inside the synthesis
    engine (KV cache already reserved) three or four references spilled into host RAM, so
    references are encoded first by this engine, which is stopped before synthesis starts.
    """

    kv_cache_blocks: int = 64
    max_num_seqs: int = 1
    max_num_batched_tokens: int = 4096
    max_model_len: int = 4096
    # 0.9 overflowed when the desktop already held part of the card.
    gpu_memory_utilization: float = 0.6


START_TIMEOUT = 900.0  # seconds for an engine to load (weights, warmup, graph capture)
ENCODE_TIMEOUT = 300.0  # seconds to encode one reference (a minute of audio takes seconds)
STOP_TIMEOUT = 30.0
# Seconds given to the engine's loop thread to end once stopped.
LOOP_JOIN = 5.0


class IdentityError(RuntimeError):
    """The image does not hold the engine the cache keys were made for."""


def apply_runtime_env() -> None:
    os.environ.update(RUNTIME_ENV)


def _pins() -> Any:
    import sys

    if str(IMAGE_DIR) not in sys.path:
        sys.path.append(str(IMAGE_DIR))
    import pinned_models

    return pinned_models


def added_lines(patch: str) -> dict[str, list[str]]:
    """The lines a unified diff adds, by target file (``b/`` stripped), blank ones left out."""
    out: dict[str, list[str]] = {}
    target = None
    for line in patch.splitlines():
        if line.startswith("+++ "):
            name = line[4:].split("\t")[0].strip()
            target = name[2:] if name.startswith("b/") else name
            out.setdefault(target, [])
        elif line.startswith("+") and target is not None and line[1:].strip():
            out[target].append(line[1:].rstrip())
    return out


def identity_problems(revision: str, version: str, patches_dir: Path, site: Path) -> list[str]:
    """What differs between the image and ``ENGINE_IDENTITY`` (empty: the same engine)."""
    problems = []
    if not revision.startswith(ENGINE_MODEL_REVISION):
        problems.append(f"model revision {revision[:12]}, expected {ENGINE_MODEL_REVISION}")
    if version != ENGINE_PACKAGE_VERSION:
        problems.append(f"{ENGINE_PACKAGE} {version}, expected {ENGINE_PACKAGE_VERSION}")
    for name, sha in ENGINE_PATCHES.items():
        path = patches_dir / f"{name}.patch"
        if not path.is_file():
            problems.append(f"patch {name} is not in the image")
            continue
        if file_sha(path) != sha:
            problems.append(f"patch {name} in the image differs from the one the keys name")
            continue
        for target, lines in added_lines(path.read_text(encoding="utf-8")).items():
            try:
                text = {
                    x.rstrip() for x in (site / target).read_text(encoding="utf-8").splitlines()
                }
            except OSError:
                problems.append(f"patch {name}: {target} is missing")
                continue
            if not all(line in text for line in lines):
                problems.append(f"patch {name} is not applied to {target}")
    return problems


def check_identity() -> None:
    """Refuse to synthesize with another engine than the keys name (``ENGINE_IDENTITY``)."""
    from importlib import metadata, util

    pins = _pins()
    spec = util.find_spec("nanovllm_voxcpm")
    if spec is None or not spec.submodule_search_locations:
        raise IdentityError(f"{ENGINE_PACKAGE} is not installed in this image")
    site = Path(next(iter(spec.submodule_search_locations))).parent
    problems = identity_problems(
        pins.MODELS["voxcpm2"].revision,
        metadata.version(ENGINE_PACKAGE),
        IMAGE_DIR / "patches",
        site,
    )
    if problems:
        raise IdentityError(
            f"the engine image is not the one the cache keys name ({ENGINE_IDENTITY}): "
            + "; ".join(problems)
            + ". Rebuild the image from this version's docker/ folder (the Windows engine: run "
            "fullcast engine install)."
        )


def model_folder(cache: Path) -> str:
    """The pinned VoxCPM2 snapshot in the model cache (downloaded once if missing)."""
    from fullcast.worker.models import model_dir

    return model_dir("voxcpm2", cache)


LORA_LISTS = ("target_modules_lm", "target_modules_dit", "target_proj_modules")


def lora_problem(folder: Path) -> str | None:
    """Why the engine could not use this LoRA folder's settings (None: it can). Checked
    before the engine starts, so that one bad folder fails its own lines only."""
    try:
        data = json.loads((folder / "lora_config.json").read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as exc:
        return f"lora_config.json cannot be read ({type(exc).__name__})"
    block = data.get("lora_config", data) if isinstance(data, dict) else None
    if not isinstance(block, dict):
        return "lora_config.json holds no settings"
    rank = block.get("r")
    if isinstance(rank, bool) or not isinstance(rank, int) or rank <= 0:
        return "lora_config.json has no rank r"
    for name in LORA_LISTS:
        value = block.get(name)
        if value is not None and not (
            isinstance(value, list) and all(isinstance(x, str) for x in value)
        ):
            return f"lora_config.json: {name} is not a list of names"
    return None


def lora_config(folders: Sequence[Path]) -> Any:
    """One LoRA setting for every voice of the volume: slots for each, the largest rank,
    every part and module any of them adapts."""
    from nanovllm_voxcpm.models.voxcpm2.config import LoRAConfig

    blocks = []
    for folder in folders:
        data = json.loads((folder / "lora_config.json").read_text(encoding="utf-8-sig"))
        blocks.append(data.get("lora_config", data))

    def union(name: str) -> list[str]:
        out: list[str] = []
        for block in blocks:
            out += [m for m in block.get(name) or [] if m not in out]
        return out

    return LoRAConfig(
        enable_lm=any(b.get("enable_lm") for b in blocks),
        enable_dit=any(b.get("enable_dit") for b in blocks),
        enable_proj=any(b.get("enable_proj") for b in blocks),
        max_loras=len(blocks),
        max_lora_rank=max(int(b["r"]) for b in blocks),
        target_modules_lm=union("target_modules_lm"),
        target_modules_dit=union("target_modules_dit"),
        target_proj_modules=union("target_proj_modules"),
    )


@dataclass(frozen=True)
class SpeechRequest:
    """One take for the engine. ``reference_text`` None: timbre only (the reference's
    sound without its words)."""

    text: str
    latents: bytes
    reference_text: str | None
    lora: str | None
    seed: int
    cfg: float


class _Loop:
    """An asyncio loop on a daemon thread of its own."""

    def __init__(self, name: str) -> None:
        self.loop = asyncio.new_event_loop()
        self.thread = threading.Thread(target=self.loop.run_forever, name=name, daemon=True)
        self.thread.start()

    def run(self, coroutine: Any, timeout: float | None = None) -> Any:
        """The coroutine's result; on a timeout it is cancelled before ``TimeoutError``."""
        future = asyncio.run_coroutine_threadsafe(coroutine, self.loop)
        try:
            return future.result(timeout)
        except BaseException:
            future.cancel()
            raise

    def submit(self, coroutine: Any) -> Future:
        return asyncio.run_coroutine_threadsafe(coroutine, self.loop)

    def close(self) -> None:
        self.loop.call_soon_threadsafe(self.loop.stop)
        self.thread.join(LOOP_JOIN)
        if not self.thread.is_alive():  # its pending callbacks and tasks go with it
            self.loop.close()


class NanoEngine:
    """A synthesis engine for one step count, sequence count and set of LoRA folders."""

    def __init__(self, model_dir: str, steps: int, max_sequences: int,
                 loras: Sequence[Path] = (),
                 settings: GenerationSettings | None = None) -> None:  # fmt: skip
        self.steps = steps
        self.max_sequences = max_sequences
        self.loras = {str(folder): f"lora{n}" for n, folder in enumerate(loras)}
        self.sample_rate = 0
        self._settings = settings or GenerationSettings()
        self._model_dir = model_dir
        self._server: Any = None
        self._stopped = False
        self._loop = _Loop("synthesis-engine")
        try:
            self._loop.run(self._start(list(loras)), START_TIMEOUT)
        except BaseException:
            self.stop()
            raise

    async def _start(self, loras: list[Path]) -> None:
        from nanovllm_voxcpm import VoxCPM

        s = self._settings
        extra = {"lora_config": lora_config(loras)} if loras else {}
        self._server = VoxCPM.from_pretrained(
            model=self._model_dir,
            inference_timesteps=self.steps,
            max_num_seqs=self.max_sequences,
            gpu_memory_utilization=s.gpu_memory_utilization,
            max_num_batched_tokens=s.max_num_batched_tokens,
            max_model_len=s.max_model_len,
            devices=[0],
            **extra,
        )
        await self._server.wait_for_ready()
        info = await self._server.get_model_info()
        self.sample_rate = int(info["output_sample_rate"] if isinstance(info, dict)
                               else info.output_sample_rate)  # fmt: skip
        for folder, name in self.loras.items():
            await self._server.register_lora(name, folder)

    def fits(self, steps: int, max_sequences: int, loras: Sequence[str]) -> bool:
        """Whether this running engine serves a request with these settings."""
        return (
            self.alive
            and steps == self.steps
            and max_sequences == self.max_sequences
            and set(loras) <= set(self.loras)
        )

    @property
    def alive(self) -> bool:
        if self._stopped or self._server is None:
            return False
        return all(server.process.is_alive() for server in self._server.servers)

    def generate(self, request: SpeechRequest) -> Future:
        """The take's samples (float32, ``sample_rate``), as a future; cancel it to drop it.
        Asked of a stopped engine, the future fails with "the synthesis engine stopped"."""
        if self._stopped:
            stopped: Future = Future()
            stopped.set_exception(RuntimeError("the synthesis engine stopped"))
            return stopped
        return self._loop.submit(self._generate(request))

    async def _generate(self, r: SpeechRequest) -> Any:
        import numpy as np

        server = self._server
        if server is None:  # stopped while this take waited for the loop
            raise RuntimeError("the synthesis engine stopped")

        if r.reference_text is None:
            prompt: dict[str, Any] = {"ref_audio_latents": r.latents}
        else:
            prompt = {"prompt_latents": r.latents, "prompt_text": r.reference_text}
        chunks = [
            chunk
            async for chunk in server.generate(
                target_text=r.text,
                cfg_value=r.cfg,
                lora_name=self.loras[r.lora] if r.lora else None,
                seed=r.seed,
                **prompt,
            )
        ]
        return np.concatenate(chunks).astype(np.float32) if chunks else np.zeros(0, np.float32)

    def stop(self) -> None:
        """Stop the engine through the library's own ``stop`` (its process ends, its queues
        are closed), then let go of the server and the loop: the two queues the library makes
        in this process (six multiprocessing semaphores) are freed with them, instead of
        staying owned until the worker ends (the resource tracker then reports them leaked)."""
        if self._stopped:
            return
        self._stopped = True
        try:
            if self._server is not None:
                self._loop.run(self._server.stop(), STOP_TIMEOUT)
        finally:
            self._server = None
            self._loop.close()


def _open_encoder(model_dir: str, s: EncoderSettings) -> Any:
    from nanovllm_voxcpm import VoxCPM

    os.environ[KV_BLOCKS_VARIABLE] = str(s.kv_cache_blocks)
    try:
        return VoxCPM.from_pretrained(
            model=model_dir,
            max_num_seqs=s.max_num_seqs,
            max_num_batched_tokens=s.max_num_batched_tokens,
            max_model_len=s.max_model_len,
            gpu_memory_utilization=s.gpu_memory_utilization,
            devices=[0],  # no LoRA: the audio encoder has none
        )
    finally:
        del os.environ[KV_BLOCKS_VARIABLE]


def _kill(server: Any) -> None:
    """Last resort: end an engine's processes that would not stop (their GPU memory goes)."""
    for one in getattr(server, "servers", ()):
        process = getattr(one, "process", None)
        if process is not None and process.is_alive():
            process.kill()


def encode_references(model_dir: str, wavs: Sequence[Path], targets: Sequence[Path],
                      settings: EncoderSettings | None = None, *, open_encoder: Any = None,
                      load_timeout: float = START_TIMEOUT,
                      encode_timeout: float = ENCODE_TIMEOUT,
                      cancelled: Callable[[], bool] = lambda: False) -> None:  # fmt: skip
    """Encode each prepared reference into its latents file (atomic), with a small engine of
    its own. One timeout for the load and one per reference; whatever happens, the encoder
    is stopped (killed if it will not stop) before this returns: it is not one of the
    worker's engines, so nothing else would free its GPU memory."""
    s = settings or EncoderSettings()
    opener = open_encoder or (lambda: _open_encoder(model_dir, s))
    loop = _Loop("reference-encoder")
    holder: list[Any] = []

    async def start() -> None:
        holder.append(opener())  # created inside the loop: the engine needs a running loop
        await holder[0].wait_for_ready()

    async def encode(wav: Path) -> bytes:
        return await holder[0].encode_latents(wav.read_bytes(), "wav")

    try:
        loop.run(start(), load_timeout)
        for wav, target in zip(wavs, targets, strict=True):
            if cancelled():
                break
            latents = loop.run(encode(wav), encode_timeout)
            target.parent.mkdir(parents=True, exist_ok=True)
            temporary = target.with_name(target.name + ".part")
            temporary.write_bytes(latents)
            os.replace(temporary, target)
    finally:
        try:
            if holder:
                loop.run(holder[0].stop(), STOP_TIMEOUT)
        except BaseException:
            _kill(holder[0])
            raise
        finally:
            loop.close()
