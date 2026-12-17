"""Check the prefix-cache adapter patch (patches/nanovllm-prefix-cache-adapter.patch).

Unpatched, the engine's prompt prefix cache keys blocks on prompt content only, so a LoRA
request reuses KV computed without that LoRA (or with another one) for the same prompt.

``unit`` (CPU, no model): drives the BlockManager directly with fake sequences.
``engine`` (GPU): one engine with a LoRA, requests in a fixed order, records how many prompt
tokens each request found in the cache, and writes every take. Session A: base, LoRA, LoRA,
LoRA again after unloading and re-loading the adapter, base. Session B (fresh engine): LoRA,
base, base, then a second sentence with LoRA and base. The first request under an adapter it
has not seen must find 0 cached tokens.

Not part of the engine image: mount ``docker/`` into the container to run it.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))  # docker/
import pinned_models  # noqa: E402
import smoke_test  # noqa: E402  (also sets the runtime environment before torch is imported)

ALLOCATIONS: list[dict] = []


def _install_hooks() -> None:
    try:
        from nanovllm_voxcpm.engine.block_manager import BlockManager
        from nanovllm_voxcpm.models.voxcpm2.server import VoxCPM2ServerImpl
    except ImportError:  # host-side import: nothing to hook
        return

    original = BlockManager.allocate

    def allocate(self, seq):
        original(self, seq)
        ALLOCATIONS.append(
            {
                "adapter_id": getattr(seq, "adapter_id", None),
                "prompt_tokens": len(seq),
                "cached_tokens": seq.num_cached_tokens,
            }
        )

    def bench_allocations(self) -> list[dict]:
        out = list(ALLOCATIONS)
        ALLOCATIONS.clear()
        return out

    BlockManager.allocate = allocate
    VoxCPM2ServerImpl.bench_allocations = bench_allocations


_install_hooks()


class FakeSeq:
    """The part of ``Sequence`` the BlockManager uses."""

    def __init__(self, token_ids: list, adapter_id: int | None, block_size: int):
        self.token_ids = token_ids
        self.adapter_id = adapter_id
        self.block_size = block_size
        self.block_table: list[int] = []
        self.num_cached_tokens = 0

    def __len__(self) -> int:
        return len(self.token_ids)

    @property
    def num_blocks(self) -> int:
        return (len(self.token_ids) + self.block_size - 1) // self.block_size

    def block(self, i: int) -> list:
        return self.token_ids[i * self.block_size : (i + 1) * self.block_size]


def unit() -> dict:
    from nanovllm_voxcpm.engine.block_manager import BlockManager

    bs = 256
    bm = BlockManager(num_blocks=64, block_size=bs)
    assert hasattr(bm, "chain_root"), "prefix-cache adapter patch is not applied"
    prompt = list(range(3 * bs + 10))  # three full blocks and a partial one

    def run(adapter_id):
        seq = FakeSeq(prompt, adapter_id, bs)
        bm.allocate(seq)
        cached = seq.num_cached_tokens
        bm.deallocate(seq)
        return cached

    results = {
        "base_first": run(None),
        "adapter0_after_base": run(0),
        "adapter0_again": run(0),
        "adapter1_after_adapter0": run(1),
        "base_after_adapters": run(None),
    }
    assert results == {
        "base_first": 0,
        "adapter0_after_base": 0,
        "adapter0_again": 3 * bs,
        "adapter1_after_adapter0": 0,
        "base_after_adapters": 3 * bs,
    }, results
    # Base sequences keep the unpatched key, so base caching is unchanged.
    assert bm.chain_root(FakeSeq(prompt, None, bs)) == -1
    # One adapter always gives the same key; two adapters never share one.
    assert bm.chain_root(FakeSeq([], 0, bs)) == bm.chain_root(FakeSeq([], 0, bs))
    assert bm.chain_root(FakeSeq([], 0, bs)) != bm.chain_root(FakeSeq([], 1, bs))
    return {"ok": True, "cached_tokens": results}


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Prefix-cache adapter patch check.")
    p.add_argument("mode", choices=["unit", "engine"])
    p.add_argument("--reference", type=Path)
    p.add_argument("--transcript-file", type=Path)
    p.add_argument("--latents", type=Path, help="reference latents (from smoke_test)")
    p.add_argument("--lora", type=Path)
    p.add_argument("--text", action="append", help="two sentences: the first is repeated")
    p.add_argument("--steps", type=int, default=10)
    p.add_argument("--seed", type=int, default=42)
    p.add_argument("--cfg", type=float, default=2.0)
    p.add_argument("--output-dir", type=Path)
    p.add_argument("--model-cache", type=Path, default=pinned_models.DEFAULT_CACHE)
    p.add_argument("--voxcpm-dir")
    return p


async def session(args, plan: list[tuple[str, int, bool]], out_dir: Path) -> list[dict]:
    """plan: (action, sentence index, with LoRA); action is "take" or "reload"."""
    import numpy as np
    import soundfile as sf
    from nanovllm_voxcpm import VoxCPM

    s = smoke_test.EngineSettings()
    pool = VoxCPM.from_pretrained(
        model=args.voxcpm_path,
        inference_timesteps=args.steps,
        max_num_seqs=s.max_num_seqs,
        gpu_memory_utilization=s.gpu_memory_utilization,
        max_num_batched_tokens=s.max_num_batched_tokens,
        max_model_len=s.max_model_len,
        devices=[0],
        lora_config=smoke_test.lora_config_from_dir(args.lora),
    )
    latents = args.latents.read_bytes()
    prompt = args.transcript_file.read_text(encoding="utf-8").strip()
    out_dir.mkdir(parents=True, exist_ok=True)
    records = []
    try:
        await pool.wait_for_ready()
        server = pool.servers[0]
        sr = int((await pool.get_model_info())["output_sample_rate"])
        await pool.register_lora("voice", str(args.lora))
        for k, (action, index, with_lora) in enumerate(plan, start=1):
            if action == "reload":
                await pool.unregister_lora("voice")
                await pool.register_lora("voice", str(args.lora))
                records.append({"step": k, "action": "reload adapter"})
                continue
            chunks = [
                c
                async for c in pool.generate(
                    target_text=args.text[index],
                    prompt_latents=latents,
                    prompt_text=prompt,
                    cfg_value=args.cfg,
                    lora_name="voice" if with_lora else None,
                    seed=args.seed,
                )
            ]
            wav = np.concatenate(chunks).astype(np.float32) if chunks else np.zeros(0, np.float32)
            name = f"{k:02d}_sentence{index + 1}_{'lora' if with_lora else 'base'}.wav"
            sf.write(str(out_dir / name), wav, sr)
            allocs = await server.submit("bench_allocations")  # one per admission
            records.append({"step": k, "file": name, "lora": with_lora, "admissions": len(allocs),
                            **allocs[0]})  # fmt: skip
    finally:
        await pool.stop()
    return records


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.mode == "unit":
        print(json.dumps(unit(), indent=2))
        return 0
    args.voxcpm_path = pinned_models.resolve("voxcpm2", args.model_cache, args.voxcpm_dir)
    plan_a = [("take", 0, False), ("take", 0, True), ("take", 0, True), ("reload", 0, True),
              ("take", 0, True), ("take", 0, False)]  # fmt: skip
    plan_b = [("take", 0, True), ("take", 0, False), ("take", 0, False),
              ("take", 1, True), ("take", 1, False)]  # fmt: skip
    report = {
        "session_a": asyncio.run(session(args, plan_a, args.output_dir / "session_a")),
        "session_b": asyncio.run(session(args, plan_b, args.output_dir / "session_b")),
    }
    a, b = report["session_a"], report["session_b"]
    # First request under an adapter (or without one) the engine has not seen: nothing cached.
    must_be_zero = [a[0], a[1], a[4], b[0], b[1]]
    report["ok"] = all(r["cached_tokens"] == 0 for r in must_be_zero) and a[2]["cached_tokens"] > 0
    text = json.dumps(report, indent=2)
    (args.output_dir / "report.json").write_text(text, encoding="utf-8")
    print(text)
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
