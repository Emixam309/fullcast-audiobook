# Changing the number of diffusion steps in a running engine

## Question

The pipeline uses several diffusion step counts (10, 16 and 25) for different kinds of
lines. nano-vllm-voxcpm 2.0.4 takes `inference_timesteps` when the engine starts. Can the
count change without a restart, and is the audio then the same as with an engine started
directly with that count?

## Where the count lives

- `UnifiedCFM.inference_timesteps` (`models/voxcpm2/model.py`) is a plain int, read on every
  forward call to build the Euler time span. The Euler loop (`model_utils_cfm.solve_euler`)
  is a Python loop, so CUDA graph capture unrolls it.
- `BaseModelRunner.capture_cudagraph` (`engine/model_runner.py`) captures two families of
  graphs at start-up, one graph per batch size, base and LoRA: the decode graphs (backbone and
  diffusion) and `prefill_diffusion_graphs` (diffusion only). Both have the count baked in.
  Eager paths read it live.
- The engine has a prompt prefix cache (`engine/block_manager.py`), in chained blocks of 256
  tokens. Its key is the prompt: prompt text, then target text, then the reference latents
  (`models/voxcpm2/engine.py`, `add_request`). Upstream, the key has no LoRA adapter in it;
  `patches/nanovllm-prefix-cache-adapter.patch` adds it (see "LoRA and the prefix cache").

## Options measured

| Option | How | Switch time | Engine VRAM (device used, MiB) | Audio vs direct start |
|---|---|---|---|---|
| (c) restart | stop the engine, start a new one | 36-41 s cold start | 10450 (10 steps), 10874 (16), 11510 (25) | reference |
| (a) re-capture | set the attribute, drop both graph families, capture again | 8.64 s (to 16), 12.55 s (to 25), 6.13 s (back to 10); first capture of a count in (b): 9.2 s (16), 13.1-13.9 s (25) | stays at the high-water mark: 11544 after 25 steps, also after going back to 10 | bit-identical (base); LoRA: see below |
| (b) one graph set per count | capture each count once, keep all sets, swap pointers | first use as (a); later 0.0 s | 14322 with 3 sets (+3.6 GB); device peak 15.4 GB of 16 GB | bit-identical (base); LoRA: see below |
| (d) eager, count per batch | `enforce_eager=True`, set the attribute | 0.0 s | 9632 | not identical to graph mode (other kernels); repeatable without LoRA |

Generation time of one short sentence (2.7-3 s of audio), one request at a time:

| Steps | Graphs, base | Graphs, LoRA | Eager, base | Eager, LoRA |
|---|---|---|---|---|
| 10 | 0.50-0.56 s | 0.61-0.69 s | 2.4-2.5 s | 4.2-4.4 s |
| 16 | 0.65-0.71 s | 0.77-0.87 s | 3.5-3.6 s | 5.8-6.5 s |
| 25 | 0.87-0.95 s | 1.04-1.16 s | 5.0-5.3 s | 8.6-9.6 s |

The first LoRA takes of a fresh container are slower (about 1.2 s). Likely, not tested:
Triton compiles its kernels into a cache that does not outlive the container (the old
container had one baked in).

Cold start of one engine (10 steps, LoRA enabled, weights read from a bind-mounted cache):

| Phase | Time |
|---|---|
| `init_model` (weights and audio VAE load) | 21.3-23.5 s |
| `warmup_model` | 2.1-2.7 s |
| `allocate_kv_cache` | 0.03 s |
| `capture_cudagraph` | 6.8-9.7 s (10 steps), 9.5-11.9 s (16), 11.5-12.8 s (25) |
| ready, end to end | 36-41 s (eager: 27 s) |

### How "identical" was judged

The same sentences, reference, seed and cfg were generated with and without a LoRA, one
request at a time, then compared sample by sample and by mean absolute log-mel difference.

- **Without a LoRA, generation is repeatable for the same engine state.** Two cold starts given
  the same requests in the same order give bit-identical audio, and so do two different
  images built from the same versions. The prefix-cache state is part of that state (see
  below): the same request gives different audio as a cache hit or as a cache miss.
- **With a LoRA it is not repeatable.** Two cold starts of the same engine differ by 0.5 to
  5.1 dB mean log-mel, and sometimes by one 0.16 s frame in duration. Likely, not tested: the
  LoRA shrink kernel uses `split_k=64` for fewer than 128 rows and accumulates with
  `tl.atomic_add`, so the summation order varies.
- **So the audio comparison cannot check LoRA takes after a switch.** The natural variation
  band (up to 5.1 dB) is wider than the known corruption it would have to detect (2.4 dB for
  a warm-cache base take). For LoRA, only the transcript and the speaker similarity are
  claimed (see "LoRA after a switch").

### The prefix cache must be cleared on a switch

1. **A cache hit gives different audio from a cache miss.** This was measured in a control
   run: one engine, no capture and no switch, the same requests sent twice. In the second
   round the prompts hit the cache from the first, and the base takes differed by 0.65 and
   2.43 dB mean log-mel (one duration changed).
   - A direct start sees cold-cache prompts.
   - After a switch, (a) and (b) without clearing saw warm ones. Their audio differed from a
     direct start, by up to 19 dB mean log-mel for one take.
2. **A capture also writes into the live KV cache** (likely, not tested: from the code, not
   measured apart from point 1). Capture runs the model on dummy inputs whose `slot_mapping` is zero, so their KV
   writes land in block 0. That block may hold a cached prompt prefix.

Clearing the prefix cache on every switch removes both effects. The engine must be idle,
and prompts are recomputed once. With that, (a) and (b) match a direct start bit for bit
(without LoRA).

### LoRA after a switch

The switch runs predate the prefix-cache patch, so each LoRA take there followed the base take
of the same sentence and reused its prompt KV. For those takes, only the following is claimed:

- all 64 LoRA takes of the experiment were transcribed exactly by Whisper (similarity 1.0);
- their speaker similarity to the reference (ECAPA cosine) stayed in one band, 0.70 to 0.83.

That band covers every run, including the corrupted `--keep-prefix-cache` one (0.74 to 0.83).
So these two measures do not detect the defect either: a LoRA defect after a switch would go
unnoticed by every check made here.

## LoRA and the prefix cache

Upstream, the prefix-cache key ignores the LoRA adapter, and blocks are 256 tokens, chained.
Block 0 starts with the reference transcript. So a LoRA request reuses the KV of an earlier
request without that LoRA (or with another one) whenever their first 256 prompt tokens match.
That includes different sentences that share a reference and a long transcript.

`patches/nanovllm-prefix-cache-adapter.patch` starts the hash chain of a LoRA sequence from a
key derived from its adapter id:

- base sequences keep the upstream key (-1), so base caching is unchanged;
- the engine never reuses adapter ids, so an adapter that is unloaded and loaded again (or
  another adapter in the same slot) starts from a new key.

The patch is checked in two ways:

- **On CPU** (`bench/prefix_cache_check.py unit`): with the patch the cached-token counts are
  base 0, adapter A 0, adapter A again 768, adapter B 0, base again 768. Without it the check
  fails.
- **In the engine** (`bench/prefix_cache_check.py engine`, prompt of 690 tokens). Every first
  request under an adapter the engine has not seen found 0 cached tokens:
  - base, then LoRA: 0, then 0;
  - LoRA again: 512 cached;
  - after unloading and re-loading the adapter (new adapter id): 0;
  - in a fresh engine, LoRA then base: 0, then 0;
  - a second sentence on the same reference: 256 cached (block 0, the transcript), only under
    the same adapter.
- **Base takes that found nothing in the cache** are bit-identical to a cold engine's.

### Old image against new image, on a cold cache

Setup:

- 3 fresh engines per image, 3 sentences each, LoRA takes first;
- the old image is unpatched, so its sessions were LoRA-only;
- the new image had the prefix-cache patch.

Results:

- all 18 LoRA takes were transcribed exactly;
- durations are equal sentence by sentence (2.72, 2.72 and 3.04 s);
- speaker similarity to the reference:

| Sentence | Old image | New image |
|---|---|---|
| 1 | 0.686-0.746 | 0.688-0.741 |
| 2 | 0.772-0.773 | 0.771-0.775 |
| 3 | 0.798-0.813 | 0.798-0.811 |

Mean log-mel difference, by sentence:

| Pair | 1 | 2 | 3 |
|---|---|---|---|
| clean old vs clean old (3 pairs) | 0.70-4.47 dB | 0.47-0.59 dB | 1.05-1.56 dB |
| clean new vs clean new (3 pairs) | 0.58-4.44 dB | 0.47-0.58 dB | 0.76-1.67 dB |
| clean old vs clean new (9 pairs) | 0.59-4.47 dB | 0.40-0.60 dB | 0.55-1.73 dB |
| contaminated vs clean (12 pairs) | 1.45-5.10 dB | 1.00-2.97 dB | 1.11-2.09 dB |

The old and new images agree within their own variation.

The earlier takes, where each LoRA take followed the base take of the same sentence, differ
from clean ones by more than clean takes differ from each other:

- sentence 2: about 1.8 dB against 0.5 dB on average;
- sentence 1: the duration changed in 9 of 12 pairs (2.88 s instead of 2.72 s).

Their transcripts were exact and their speaker similarity was in the same range (0.73-0.75,
0.76-0.78, 0.80). So the contamination changes the signal measurably, but no effect on
intelligibility or voice likeness was measured. Earlier productions that used one reference
both with and without a LoRA were in this situation. Whether it is audible was not tested.

## Decision: (c) restart between step counts

Work is grouped by step count, and the engine restarts between groups: about two restarts of
36 to 41 s per volume. Nothing is patched into the runner or the scheduler.

The other options are kept as measured, for later:

- **(a) re-capture**, as an optimisation saving about 27 s per switch. Its preconditions:
  - the engine is idle;
  - the prefix cache is cleared on each switch;
  - a patch adding a `set_inference_timesteps` method to `VoxCPM2ServerImpl`, not written
    (the tested runtime version is `bench_set_steps` in `bench/steps_bench.py`);
  - `gpu_memory_utilization` sized for the largest count, since the higher memory mark stays
    (about +1.1 GB for 25 steps).
- **(b) one graph set per count**: rejected. Its extra 3.6 GB brings the device to 15.4 GB of
  16 GB once the desktop is counted, before Whisper.
- **(d) eager**: rejected. It is 4 to 9 times slower per request and does not match
  graph-mode audio.

## How to reproduce

Inside the engine image with the repository's `docker/` mounted at `/src` (the benchmarks
are not in the image), with a reference voice, its transcript, a LoRA checkpoint and
pre-encoded reference latents (written by `smoke_test.py --latents`):

```
python /src/bench/steps_bench.py direct    --steps 10,16,25,10 ... --output-dir out/direct
python /src/bench/steps_bench.py recapture --steps 10,16,25,10 ... --output-dir out/recapture
python /src/bench/steps_bench.py cached    --steps 10,16,25,10,16,25 ... --output-dir out/cached
python /src/bench/steps_bench.py eager     --steps 10,16,25,10 ... --output-dir out/eager
python /src/bench/compare_takes.py out/direct/round2_steps16 out/recapture/round2_steps16
python /src/bench/prefix_cache_check.py unit
python /src/bench/prefix_cache_check.py engine ... --output-dir out/prefix_check
python /opt/fullcast/smoke_test.py ... --order lora-first   # clean LoRA takes (cold cache)
python /src/bench/score_takes.py --reference ... --text ... "out/*/round*/take*_lora.wav"
```

Common arguments: `--reference`, `--transcript-file`, `--latents`, `--lora`, and `--text`
(repeatable). Add `--keep-prefix-cache` to see the corruption described above. Run one job at
a time on the GPU. Each run writes `report.json`, which holds the switch time, the engine's
own memory figures, the device-wide peak and the per-take generation times.

Measured on an RTX 4080 16 GB under Docker Desktop (WSL 2), desktop session active
(2.7 to 3.8 GB in use before the engine), engine settings from `smoke_test.EngineSettings`
(memory share 0.6, 6 sequences, 8192 batched tokens, length 3072).
