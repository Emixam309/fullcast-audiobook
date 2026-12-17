"""Benchmark: changing the number of diffusion steps of a running nano-vllm-voxcpm engine.

The step count is baked into the CUDA graphs the engine captures at start-up (the Euler loop of
the diffusion decoder is unrolled into them). This script measures the ways to change it:

- ``direct``: a fresh engine started with each step count (the reference; also cold start time);
- ``recapture``: one engine, the graphs are dropped and captured again for the new count;
- ``cached``: one engine, one graph set per step count, kept and swapped on demand;
- ``eager``: one engine without CUDA graphs (``enforce_eager``), the count is read live.

Each strategy generates the same sentences (with and without a LoRA, fixed seed, one request at a
time) after each switch and writes one wav per take plus ``report.json`` (switch time, engine
memory, generation time). Compare the takes of two runs with ``compare_takes.py``.
Not part of the engine image: mount ``docker/`` into the container to run it.

The engine runs in a spawned child process. The hooks below are installed at import time, so
they also run in that child, which re-imports this module: they add timing to the start-up
phases and two RPC methods to the server, called through its command queue.
"""

from __future__ import annotations

import argparse
import asyncio
import gc
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))  # docker/
import pinned_models  # noqa: E402
import smoke_test  # noqa: E402  (also sets the runtime environment before torch is imported)

PHASES = ("init_model", "warmup_model", "allocate_kv_cache", "capture_cudagraph")
GRAPH_ATTRS = (
    "graphs",
    "graph_vars",
    "graph_pool",
    "graph_bs",
    "prefill_diffusion_graphs",
    "prefill_diffusion_graph_vars",
)
MIB = 1024 * 1024


def _install_hooks() -> None:
    try:
        import torch
        from nanovllm_voxcpm.engine.model_runner import BaseModelRunner
        from nanovllm_voxcpm.models.voxcpm2.runner import VoxCPM2Runner
        from nanovllm_voxcpm.models.voxcpm2.server import VoxCPM2ServerImpl
    except ImportError:  # host-side import (tests): nothing to hook
        return

    def timed(cls, name):
        original = getattr(cls, name)

        def wrapper(self, *args, **kwargs):
            torch.cuda.synchronize()
            t0 = time.perf_counter()
            result = original(self, *args, **kwargs)
            torch.cuda.synchronize()
            phases = self.__dict__.setdefault("_bench_phases", {})
            phases.setdefault(name, round(time.perf_counter() - t0, 3))
            return result

        setattr(cls, name, wrapper)

    timed(VoxCPM2Runner, "init_model")
    for name in PHASES[1:]:
        timed(BaseModelRunner, name)

    def memory() -> dict:
        free, total = torch.cuda.mem_get_info()
        return {
            "torch_reserved_mib": round(torch.cuda.memory_reserved() / MIB),
            "torch_peak_reserved_mib": round(torch.cuda.max_memory_reserved() / MIB),
            "device_used_mib": round((total - free) / MIB),
        }

    def bench_info(self) -> dict:
        runner = self.llm.model_runner
        return {
            "phases_s": dict(getattr(runner, "_bench_phases", {})),
            "steps": runner.model.feat_decoder.inference_timesteps,
            "eager": runner.enforce_eager,
            "memory": memory(),
        }

    def forget_prefix_cache(block_manager) -> None:
        assert not block_manager.used_block_ids, "engine must be idle"
        block_manager.hash_to_block_id.clear()
        for block in block_manager.blocks:
            block.hash = -1
            block.token_ids = []

    def bench_set_steps(self, steps: int, keep_graphs: bool, clear_prefix_cache: bool) -> dict:
        if not self.llm.is_finished():
            raise RuntimeError("cannot change steps while requests are running")
        runner = self.llm.model_runner
        decoder = runner.model.feat_decoder
        torch.cuda.synchronize()
        t0 = time.perf_counter()
        captured = False
        if not runner.enforce_eager:
            cache = runner.__dict__.setdefault("_bench_graph_sets", {})
            current = {a: getattr(runner, a) for a in GRAPH_ATTRS}
            if keep_graphs:
                cache[decoder.inference_timesteps] = current
            for a in GRAPH_ATTRS:
                delattr(runner, a)
            del current
            if keep_graphs and steps in cache:
                for a, v in cache[steps].items():
                    setattr(runner, a, v)
            else:
                gc.collect()
                torch.cuda.empty_cache()
                decoder.inference_timesteps = steps
                # Same defaults as during the engine's own capture at start-up.
                dtype = torch.get_default_dtype()
                torch.set_default_dtype(runner.dtype)
                torch.set_default_device("cuda")
                try:
                    runner.capture_cudagraph()
                finally:
                    torch.set_default_device("cpu")
                    torch.set_default_dtype(dtype)
                captured = True
        if clear_prefix_cache:
            # A capture runs the model on dummy inputs whose KV writes land in block 0 of the
            # live cache: a cached prompt prefix there would be reused corrupted. Clearing on
            # every switch also gives each step count the same cache state as a fresh engine
            # (the prefix cache is shared across LoRA adapters, so its history matters).
            forget_prefix_cache(self.llm.scheduler.block_manager)
        decoder.inference_timesteps = steps
        torch.cuda.synchronize()
        return {
            "steps": steps,
            "switch_s": round(time.perf_counter() - t0, 3),
            "captured": captured,
            "memory": memory(),
        }

    VoxCPM2ServerImpl.bench_info = bench_info
    VoxCPM2ServerImpl.bench_set_steps = bench_set_steps


_install_hooks()


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Diffusion steps switching benchmark.")
    p.add_argument("strategy", choices=["direct", "recapture", "cached", "eager"])
    p.add_argument("--steps", default="10,16,25,10", help="comma-separated step counts, in order")
    p.add_argument("--reference", required=True, type=Path)
    p.add_argument("--transcript-file", required=True, type=Path)
    p.add_argument(
        "--latents", required=True, type=Path, help="reference latents (from smoke_test)"
    )
    p.add_argument("--lora", type=Path)
    p.add_argument("--text", action="append", required=True)
    p.add_argument("--seed", type=int, default=42)
    p.add_argument("--cfg", type=float, default=2.0)
    p.add_argument("--output-dir", required=True, type=Path)
    p.add_argument("--model-cache", type=Path, default=pinned_models.DEFAULT_CACHE)
    p.add_argument("--voxcpm-dir")
    p.add_argument(
        "--keep-prefix-cache",
        action="store_true",
        help="do not clear the prompt prefix cache after a capture (shows the corruption)",
    )
    return p


async def start_engine(args, steps: int, eager: bool):
    from nanovllm_voxcpm import VoxCPM

    s = smoke_test.EngineSettings()
    extra = {"lora_config": smoke_test.lora_config_from_dir(args.lora)} if args.lora else {}
    t0 = time.perf_counter()
    pool = VoxCPM.from_pretrained(
        model=args.voxcpm_path,
        inference_timesteps=steps,
        max_num_seqs=s.max_num_seqs,
        gpu_memory_utilization=s.gpu_memory_utilization,
        max_num_batched_tokens=s.max_num_batched_tokens,
        max_model_len=s.max_model_len,
        enforce_eager=eager,
        devices=[0],
        **extra,
    )
    await pool.wait_for_ready()
    ready_s = time.perf_counter() - t0
    if args.lora:
        await pool.register_lora("voice", str(args.lora))
    return pool, round(ready_s, 3)


async def generate_all(args, pool, latents: bytes, prompt: str, sr: int, out_dir: Path) -> list:
    import numpy as np
    import soundfile as sf

    out_dir.mkdir(parents=True, exist_ok=True)
    takes = []
    for i, text in enumerate(args.text):
        for lora in [None, "voice"] if args.lora else [None]:
            t0 = time.perf_counter()
            chunks = [
                c
                async for c in pool.generate(
                    target_text=text,
                    prompt_latents=latents,
                    prompt_text=prompt,
                    cfg_value=args.cfg,
                    lora_name=lora,
                    seed=args.seed,
                )
            ]
            wav = np.concatenate(chunks).astype(np.float32) if chunks else np.zeros(0, np.float32)
            name = f"take{i + 1:02d}_{'lora' if lora else 'base'}.wav"
            sf.write(str(out_dir / name), wav, sr)
            takes.append(
                {
                    "file": name,
                    "duration_s": round(len(wav) / sr, 3),
                    "generate_s": round(time.perf_counter() - t0, 3),
                }
            )
    return takes


async def run(args) -> dict:
    steps_list = [int(x) for x in args.steps.split(",")]
    latents = args.latents.read_bytes()
    prompt = args.transcript_file.read_text(encoding="utf-8").strip()
    report: dict = {"strategy": args.strategy, "seed": args.seed, "rounds": []}
    if args.strategy == "direct":
        for k, steps in enumerate(steps_list):
            pool, ready_s = await start_engine(args, steps, eager=False)
            try:
                server = pool.servers[0]
                info = await server.submit("bench_info")
                sr = int((await pool.get_model_info())["output_sample_rate"])
                out = args.output_dir / f"round{k + 1}_steps{steps}"
                takes = await generate_all(args, pool, latents, prompt, sr, out)
                after = await server.submit("bench_info")
            finally:
                await pool.stop()
            report["rounds"].append(
                {
                    "steps": steps,
                    "cold_start_s": ready_s,
                    "phases_s": info["phases_s"],
                    "memory_ready": info["memory"],
                    "memory_after": after["memory"],
                    "takes": takes,
                }
            )
        return report

    eager = args.strategy == "eager"
    pool, ready_s = await start_engine(args, steps_list[0], eager=eager)
    try:
        server = pool.servers[0]
        info = await server.submit("bench_info")
        report["cold_start_s"] = ready_s
        report["phases_s"] = info["phases_s"]
        report["memory_ready"] = info["memory"]
        sr = int((await pool.get_model_info())["output_sample_rate"])
        for k, steps in enumerate(steps_list):
            switch = None
            if k > 0:
                switch = await server.submit(
                    "bench_set_steps",
                    steps,
                    args.strategy == "cached",
                    not args.keep_prefix_cache,
                )
            out = args.output_dir / f"round{k + 1}_steps{steps}"
            takes = await generate_all(args, pool, latents, prompt, sr, out)
            after = await server.submit("bench_info")
            report["rounds"].append(
                {
                    "steps": steps,
                    "engine_steps": after["steps"],
                    "switch": switch,
                    "memory_after": after["memory"],
                    "takes": takes,
                }
            )
    finally:
        await pool.stop()
    return report


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    args.output_dir.mkdir(parents=True, exist_ok=True)
    args.voxcpm_path = pinned_models.resolve("voxcpm2", args.model_cache, args.voxcpm_dir)
    with smoke_test.VramSampler() as vram:
        report = asyncio.run(run(args))
    report["device_vram_mib"] = {"baseline": vram.baseline_mib, "peak": vram.peak_mib}
    text = json.dumps(report, indent=2)
    (args.output_dir / "report.json").write_text(text, encoding="utf-8")
    print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
