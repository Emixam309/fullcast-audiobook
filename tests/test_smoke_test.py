"""Pure parts of docker/smoke_test.py, tested on the host (no torch, no GPU)."""

import importlib.util
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

DOCKER = Path(__file__).resolve().parent.parent / "docker"


@pytest.fixture(scope="module")
def smoke():
    saved = dict(os.environ)  # the module sets process-wide variables on import
    spec = importlib.util.spec_from_file_location("smoke_test", DOCKER / "smoke_test.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules["smoke_test"] = module  # dataclasses look their module up there
    spec.loader.exec_module(module)
    os.environ.clear()
    os.environ.update(saved)
    return module


def test_importing_smoke_test_loads_no_gpu_library():
    code = (
        "import importlib.util, json, sys\n"
        f"spec = importlib.util.spec_from_file_location('s', {str(DOCKER / 'smoke_test.py')!r})\n"
        "m = sys.modules['s'] = importlib.util.module_from_spec(spec)\n"
        "spec.loader.exec_module(m)\n"
        "print(json.dumps([m for m in ('torch', 'nanovllm_voxcpm', 'faster_whisper',"
        " 'speechbrain', 'huggingface_hub') if m in sys.modules]))\n"
    )
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    assert out.stdout.strip() == "[]"


def test_torch_compile_disabled_against_decoder_recompile_storm(smoke):
    assert smoke.RUNTIME_ENV["TORCH_COMPILE_DISABLE"] == "1"


def test_single_compile_thread_against_cpu_saturation(smoke):
    assert smoke.RUNTIME_ENV["TORCHINDUCTOR_COMPILE_THREADS"] == "1"


def test_expandable_segments_against_cuda_cache_fragmentation(smoke):
    assert smoke.RUNTIME_ENV["PYTORCH_CUDA_ALLOC_CONF"] == "expandable_segments:True"


def test_gpu_memory_share_avoids_overflow_into_shared_memory(smoke):
    assert smoke.EngineSettings().gpu_memory_utilization <= 0.6


def test_batch_and_sequence_sizes_leave_room_for_kv_cache_after_warmup(smoke):
    s = smoke.EngineSettings()
    assert (s.max_num_batched_tokens, s.max_model_len) == (8192, 3072)


def test_concurrent_sequences_avoid_kv_eviction_stall(smoke):
    assert smoke.EngineSettings().max_num_seqs <= 6


def test_references_encoded_by_a_separate_small_engine_against_ram_spill(smoke):
    e = smoke.EncoderSettings()
    assert e.kv_cache_blocks == 64 and e.max_num_seqs == 1


def test_reference_tail_silence_against_continued_last_sound(smoke):
    assert smoke.REFERENCE_TAIL_SILENCE_S == pytest.approx(0.4)


@pytest.mark.parametrize(
    ("expected", "heard", "low", "high"),
    [
        ("Hello, world!", "hello world", 1.0, 1.0),
        ("L'été est là.", "L’été est là", 1.0, 1.0),
        ("Ein grüner Baum", "ein gruner baum", 0.6, 0.7),
        ("one two three four", "one two four", 0.85, 0.86),
        ("one two three four", "", 0.0, 0.0),
    ],
)
def test_text_similarity(smoke, expected, heard, low, high):
    assert low <= smoke.text_similarity(expected, heard) <= high


def test_parser_requires_reference_transcript_and_output(smoke):
    p = smoke.build_parser()
    with pytest.raises(SystemExit):
        p.parse_args([])
    args = p.parse_args(["--reference", "r.wav", "--transcript", "hi", "--output-dir", "out"])
    assert (args.steps, args.seed, args.language, args.lora) == (10, 42, "en", None)
    assert smoke.engine_settings(args) == smoke.EngineSettings()


def test_default_sentence_is_plain_english(smoke):
    assert re.fullmatch(r"[A-Za-z ,.']+", smoke.DEFAULT_TEXT)


def test_models_are_pinned_to_full_revisions(smoke):
    models = smoke.pinned_models.MODELS
    assert set(models) == {"voxcpm2", "whisper", "ecapa"}
    for model in models.values():
        assert re.fullmatch(r"[0-9a-f]{40}", model.revision)
