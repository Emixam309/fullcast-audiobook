"""Host-side checks of the engine image files (no Docker, no GPU)."""

import importlib.util
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DOCKER = ROOT / "docker"
PATCH = DOCKER / "patches" / "nanovllm-lora-triton.patch"
LOCK = DOCKER / "requirements.lock"
SHRINK_FILE = "nanovllm_voxcpm/lora_ops/triton_ops/lora_shrink_op.py"
FLASH_ATTN_SHA256 = "3d41b2fc55753faa7f45d6568ea73a96b96afb48b82994ab9b49bcbcb6c87588"


def lock_blocks() -> list[list[str]]:
    blocks: list[list[str]] = []
    for line in LOCK.read_text(encoding="utf-8").splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        if line[0].isspace():
            blocks[-1].append(line.strip())
        else:
            blocks.append([line.strip()])
    return blocks


def test_lock_pins_every_package_exactly_with_hashes():
    blocks = lock_blocks()
    assert len(blocks) > 20
    for block in blocks:
        head = block[0].rstrip(" \\")
        assert re.fullmatch(r"[A-Za-z0-9._-]+==[^\s=]+", head) or re.fullmatch(
            r"[A-Za-z0-9._-]+ @ https://\S+\.whl", head
        ), head
        assert any(line.startswith("--hash=sha256:") for line in block[1:]), head


def test_lock_never_replaces_the_base_torch_stack():
    names = [re.split(r"==| @ ", b[0])[0].lower() for b in lock_blocks()]
    forbidden = re.compile(r"^(torch|torchaudio|torchvision|triton|numpy|nvidia-.*)$")
    assert not [n for n in names if forbidden.match(n)]


def test_lock_contains_every_direct_requirement_at_its_pinned_version():
    lock = LOCK.read_text(encoding="utf-8")
    for line in (DOCKER / "requirements.in").read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#"):
            assert f"\n{line} \\\n" in lock, line


def test_flash_attn_comes_from_the_public_release_with_known_hash():
    block = next(b for b in lock_blocks() if b[0].startswith("flash-attn @ "))
    assert "github.com/Dao-AILab/flash-attention/releases/download/v2.8.3/" in block[0]
    assert block[1:] == [f"--hash=sha256:{FLASH_ATTN_SHA256}"]


def test_lora_triton_patch_touches_only_the_shrink_kernel():
    text = PATCH.read_text(encoding="utf-8")
    assert re.findall(r"^\+\+\+ (\S+)", text, re.M) == [f"b/{SHRINK_FILE}"]
    assert re.findall(r"^--- (\S+)", text, re.M) == [f"a/{SHRINK_FILE}"]
    assert len(re.findall(r"^@@ ", text, re.M)) == 1


def test_lora_shrink_patch_avoids_tl_dot_with_m1_rejected_by_triton_3_4():
    text = PATCH.read_text(encoding="utf-8")
    removed = [line[1:] for line in text.splitlines() if line.startswith("-") and line[1:2] != "-"]
    added = [line[1:] for line in text.splitlines() if line.startswith("+") and line[1:2] != "+"]
    assert removed == [
        "        accumulator += tl.dot(tiled_a[None, :], tiled_b, out_dtype=tl.float32)"
    ]
    code = [line for line in added if not line.strip().startswith("#")]
    assert len(code) == 1 and "tl.dot" not in code[0] and "tl.sum(" in code[0]


def test_patch_is_lf_only():
    assert b"\r\n" not in PATCH.read_bytes()


def test_dockerfile_pins_base_and_installs_lock_without_resolving():
    text = (DOCKER / "Dockerfile").read_text(encoding="utf-8")
    assert re.search(r"^FROM pytorch/pytorch:2\.8\.0-cuda12\.8-cudnn9-devel@sha256:[0-9a-f]{64}$",
                     text, re.M)  # fmt: skip
    installs = re.findall(r"pip install[^\n]*", text)
    assert installs == [
        "pip install --no-cache-dir --no-deps --no-build-isolation --require-hashes"
        " -r /tmp/requirements.lock \\",
        "pip install --no-cache-dir --no-deps --require-hashes --only-binary :all:"
        ' --target "$FULLCAST_SEPARATOR_ROFORMER" -r /tmp/requirements-roformer.lock \\',
        "pip install --no-cache-dir --no-deps --require-hashes --only-binary :all:"
        " --no-binary antlr4-python3-runtime --no-build-isolation"
        ' --target "$FULLCAST_STRUCTURE_MODEL" -r /tmp/requirements-structure.lock \\',
    ]


def test_dockerfile_fails_when_the_patch_no_longer_applies():
    text = (DOCKER / "Dockerfile").read_text(encoding="utf-8")
    assert "sha256sum --check --strict" in text and SHRINK_FILE in text
    assert "--fuzz=0" in text and "--forward" in text
    assert "|| true" not in text


PREFIX_PATCH = DOCKER / "patches" / "nanovllm-prefix-cache-adapter.patch"
BLOCK_MANAGER = "nanovllm_voxcpm/engine/block_manager.py"


def test_prefix_cache_patch_touches_only_the_block_manager():
    text = PREFIX_PATCH.read_text(encoding="utf-8")
    assert re.findall(r"^\+\+\+ (\S+)", text, re.M) == [f"b/{BLOCK_MANAGER}"]
    assert re.findall(r"^--- (\S+)", text, re.M) == [f"a/{BLOCK_MANAGER}"]
    assert b"\r\n" not in PREFIX_PATCH.read_bytes()


def test_prefix_cache_keyed_by_adapter_so_lora_never_reuses_base_kv():
    text = PREFIX_PATCH.read_text(encoding="utf-8")
    removed = [line[1:].strip() for line in text.splitlines() if line.startswith("-")][1:]
    added = [line[1:].strip() for line in text.splitlines() if line.startswith("+")][1:]
    # Both places that start a block hash chain now start from the adapter's key.
    assert removed == [
        "h = -1",
        "prefix = self.blocks[block_table[-2]].hash if len(block_table) > 1 else -1",
    ]
    assert "h = self.chain_root(seq)" in added
    assert any(line.endswith("else self.chain_root(seq)") for line in added)
    assert 'adapter_id = getattr(seq, "adapter_id", None)' in added
    assert "return -1" in added  # base sequences keep the unpatched key


def test_dockerfile_checks_and_applies_both_patches():
    text = (DOCKER / "Dockerfile").read_text(encoding="utf-8")
    assert BLOCK_MANAGER in text
    assert text.count("patch -p1 --forward --fuzz=0") == 2
    assert "nanovllm-prefix-cache-adapter.patch" in text


def test_engine_licence_ships_next_to_the_patches():
    text = (DOCKER / "patches" / "LICENSE.nanovllm-voxcpm").read_text(encoding="utf-8")
    assert "MIT License" in text and "Permission is hereby granted" in text


def test_benchmarks_stay_out_of_the_runtime_image():
    text = (DOCKER / "Dockerfile").read_text(encoding="utf-8")
    copies = re.findall(r"^COPY (.+)$", text, re.M)
    assert not any("bench" in c for c in copies)
    ignore = (DOCKER / ".dockerignore").read_text(encoding="utf-8")
    assert "bench" not in ignore


def test_dockerfile_records_ffmpeg_version():
    text = (DOCKER / "Dockerfile").read_text(encoding="utf-8")
    assert "ffmpeg-version.txt" in text and "ffmpeg version 4.4.2" in text


def test_dockerfile_fetches_the_training_code_by_its_manifest():
    text = (DOCKER / "Dockerfile").read_text(encoding="utf-8")
    assert "COPY fetch_trainer.py voxcpm-trainer.sha256 /tmp/trainer/" in text
    assert (
        "python /tmp/trainer/fetch_trainer.py /tmp/trainer/voxcpm-trainer.sha256"
        " /opt/fullcast/voxcpm-train" in text
    )
    assert re.search(r"^ENV FULLCAST_LORA_TRAINER=/opt/fullcast/voxcpm-train$", text, re.M)
    for forbidden in ("git clone", "curl", "wget"):
        assert forbidden not in text


def test_dockerignore_lets_the_training_code_files_in():
    lines = (DOCKER / ".dockerignore").read_text(encoding="utf-8").splitlines()
    assert "!fetch_trainer.py" in lines and "!voxcpm-trainer.sha256" in lines


def test_guard_imports_what_the_lock_adds():
    text = (DOCKER / "Dockerfile").read_text(encoding="utf-8")
    guard = text[text.index("# Guard:") :]
    guard = guard[: guard.index("\n\n")]
    for module in ("demucs", "beat_this", "argbind", "datasets", "tensorboardX", "matplotlib"):
        assert re.search(rf"\b{module}\b", guard), module
    assert "voxcpm.training" in guard and "FULLCAST_LORA_TRAINER" in guard
    assert "pip check" in guard


def test_dockerfile_installs_no_system_package_beyond_ffmpeg():
    text = (DOCKER / "Dockerfile").read_text(encoding="utf-8")
    installs = re.findall(r"apt-get install[^\n]*", text)
    assert len(installs) == 1
    names = [w for w in installs[0].split()[2:] if not w.startswith("-") and w != "\\"]
    assert names == ["ffmpeg"]


# Every name==version head of the lock as it stood before Demucs, beat_this and the training
# packages were added. A regeneration that moves one of these changes this list in the same
# commit, on purpose.
MEASURED = """
annotated-doc==0.0.5 annotated-types==0.8.0 anyio==4.14.2 audioread==3.1.0 av==18.1.1
click==8.5.1 cloudpickle==3.1.2 ctranslate2==4.8.2 einops==0.8.2 faster-whisper==1.2.1
flatbuffers==25.12.19 h11==0.16.0 hf-xet==1.6.0 httpcore==1.0.9 httpx==0.28.1
huggingface-hub==1.33.0 hyperpyyaml==1.2.3 joblib==1.6.0 lazy-loader==0.6 librosa==0.11.0
llvmlite==0.49.0 markdown-it-py==4.2.0 mdurl==0.1.2 nano-vllm-voxcpm==2.0.4 narwhals==2.26.0
numba==0.67.0 onnxruntime==1.30.0 pooch==1.9.0 protobuf==7.36.2 pydantic==2.13.5
pydantic-core==2.46.5 pyloudnorm==0.2.0 regex==2026.9.10 rich==15.0.0 safetensors==0.8.0
scikit-learn==1.9.1 scipy==1.17.1 sentencepiece==0.2.2 shellingham==1.5.4 soundfile==0.14.0
soxr==1.1.0 speechbrain==1.1.1 threadpoolctl==3.7.0 tokenizers==0.23.2 torchcodec==0.7.0
transformers==5.17.0 typer==0.27.2 typing-inspection==0.4.2 xxhash==4.0.1
""".split()


def lock_heads() -> set[str]:
    return {block[0].rstrip(" \\") for block in lock_blocks()}


def test_lock_keeps_every_version_measured_so_far():
    assert len(MEASURED) == 49
    assert not [pin for pin in MEASURED if pin not in lock_heads()]


# Packages the engine image must never install:
# - audio-separator, diffq: a non-commercial licence (diffq, CC BY-NC, required by audio-separator);
# - onnx-weekly, onnxruntime-gpu: they overwrite the onnxruntime module the lock pins;
# - funasr, modelscope, gradio, voxcpm: dependencies of a web interface, not of the engine;
# - madmom, natten, essentia, essentia-tensorflow, laion-clap, msclap: music-analysis stacks the
#   engine does not use, several with a non-commercial licence on their code or models.
LEFT_OUT = (
    "audio-separator",
    "diffq",
    "onnx-weekly",
    "onnxruntime-gpu",
    "funasr",
    "modelscope",
    "gradio",
    "voxcpm",
    "madmom",
    "natten",
    "essentia",
    "essentia-tensorflow",
    "laion-clap",
    "msclap",
)


def test_lock_leaves_out_what_the_engine_must_not_install():
    names = {re.split(r"==| @ ", b[0])[0].lower() for b in lock_blocks()}
    assert not names & set(LEFT_OUT)


def test_requirements_name_the_separation_beats_and_training_packages():
    lines = (DOCKER / "requirements.in").read_text(encoding="utf-8").splitlines()
    for pin in (
        "demucs==4.1.0",
        "beat-this==1.1.0",
        "argbind==0.3.9",
        "datasets==3.6.0",
        "tensorboardx==2.6.5",
        "matplotlib==3.11.2",
    ):
        assert pin in lines, pin


# Versions of the previous engine container, the one existing LoRA adapters were trained in;
# the lock tool was run with them as preferences.
TRAINED_WITH = (
    "pandas==3.0.6",
    "pyarrow==25.0.1",
    "lameenc==1.8.4",
    "python-dateutil==2.9.0.post0",
    "aiohttp==3.14.3",
    "multidict==6.9.1",
    "fonttools==4.66.0",
    "pyparsing==3.3.3",
)


def test_lock_holds_the_versions_the_previous_engine_trained_with():
    assert not [pin for pin in TRAINED_WITH if pin not in lock_heads()]


LAYER_LIST = DOCKER / "requirements-roformer.in"
LAYER_LOCK = DOCKER / "requirements-roformer.lock"
LAYER_PINS = (
    "absl-py==2.5.0",
    "audio-separator==0.47.0",
    "beartype==0.18.5",
    "ml-collections==1.1.0",
    "pydub==0.25.1",
    "rotary-embedding-torch==0.6.5",
)


def layer_blocks() -> list[list[str]]:
    blocks: list[list[str]] = []
    for line in LAYER_LOCK.read_text(encoding="utf-8").splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        if line[0].isspace():
            blocks[-1].append(line.strip())
        else:
            blocks.append([line.strip()])
    return blocks


def test_layer_lock_pins_exactly_its_six_packages_with_hashes():
    blocks = layer_blocks()
    heads = [block[0].rstrip(" \\") for block in blocks]
    assert heads == list(LAYER_PINS)
    for block in blocks:
        assert any(line.startswith("--hash=sha256:") for line in block[1:]), block[0]
    for line in LAYER_LIST.read_text(encoding="utf-8").splitlines():
        if line.strip() and not line.startswith("#"):
            assert line.strip() in heads, line


def test_layer_lock_holds_nothing_the_image_has_or_must_not_have():
    names = {head.split("==")[0] for head in LAYER_PINS}
    assert {b[0].rstrip(" \\").split("==")[0] for b in layer_blocks()} == names
    forbidden = re.compile(r"^(torch|torchaudio|torchvision|triton|numpy|nvidia-.*)$")
    assert not [n for n in names if forbidden.match(n)]
    never = {"diffq", "onnx-weekly", "onnx2torch-py313", "onnxruntime", "onnxruntime-gpu"}
    assert not names & (never | {"samplerate", "resampy", "cython"})
    default = {re.split(r"==| @ ", b[0])[0].lower() for b in lock_blocks()}
    assert names & default == {"rotary-embedding-torch"}
    assert "rotary-embedding-torch==0.6.5" not in lock_heads()


def test_default_lock_holds_no_package_of_the_optional_layer():
    names = {re.split(r"==| @ ", b[0])[0].lower() for b in lock_blocks()}
    assert not names & {"audio-separator", "beartype", "ml-collections", "absl-py", "pydub"}
    assert "rotary-embedding-torch==0.9.2" in lock_heads()


LAYER_IF = 'if [ "$SEPARATOR_ROFORMER" = "1" ]; then'


STRUCTURE_IF = 'if [ "$STRUCTURE_MODEL" = "1" ]; then'


def layer_block(text: str, condition: str = LAYER_IF) -> str:
    """The Dockerfile from the optional layer's condition to its closing fi."""
    start = text.index(condition)
    end = re.search(r"^\s*fi\b", text[start:], re.M)
    assert end, "the optional layer's if has no fi"
    return text[start : start + end.start()]


def test_default_image_is_untouched_by_the_optional_layer():
    text = (DOCKER / "Dockerfile").read_text(encoding="utf-8")
    assert re.search(r"^ARG SEPARATOR_ROFORMER=0$", text, re.M)
    block = layer_block(text)
    outside = text.replace(block, "").replace(layer_block(text, STRUCTURE_IF), "")
    assert "--target" in block and "requirements-roformer.lock" in block
    assert "--target" not in outside
    assert "audio_separator" in block and "audio_separator" not in outside
    assert "rotary_embedding_torch.__file__" in block
    assert text.index("pip check") < text.index(LAYER_IF)
    assert text.index(LAYER_IF) < text.index("COPY pinned_models.py")
    guard = text[text.index("# Guard:") :]
    assert "audio_separator" not in guard[: guard.index("\n\n")]
    assert not re.search(r"^ENV PYTHONPATH", text, re.M)
    assert "|| true" not in text
    installs = re.findall(r"apt-get install[^\n]*", text)
    assert len(installs) == 1
    assert [w for w in installs[0].split()[2:] if not w.startswith("-") and w != "\\"] == ["ffmpeg"]
    # the copied lock is removed whatever the argument: after the fi, not inside the block
    rest = text[text.index(block) + len(block) :]
    assert re.match(r"\s*fi \\\n\s*&& rm /tmp/requirements-roformer\.lock\n", rest)


def test_layer_folder_and_argument_agree_with_the_registry():
    path = DOCKER / "pinned_models.py"
    spec = importlib.util.spec_from_file_location("pinned_models_for_image", path)
    module = importlib.util.module_from_spec(spec)
    sys.modules["pinned_models_for_image"] = module  # dataclasses look their module up there
    spec.loader.exec_module(module)
    layer = module.LAYERS["separator_roformer"]
    text = (DOCKER / "Dockerfile").read_text(encoding="utf-8")
    env = re.findall(r"^ENV FULLCAST_SEPARATOR_ROFORMER=(\S+)$", text, re.M)
    assert env == [layer.path]
    name, value = layer.build_arg.split("=")
    # the build arguments of the optional layers, in order: this layer's first
    assert re.findall(r"^ARG (\w+)=0$", text, re.M) == [name, "STRUCTURE_MODEL"]
    assert f'if [ "${name}" = "{value}" ]; then' in text


def test_dockerignore_lets_the_layer_lock_in():
    lines = (DOCKER / ".dockerignore").read_text(encoding="utf-8").splitlines()
    assert "!requirements-roformer.lock" in lines


STRUCTURE_LOCK = DOCKER / "requirements-structure.lock"
STRUCTURE_PINS = (
    "all-in-one-infer==3.1.0",
    "antlr4-python3-runtime==4.9.3",
    "demucs-infer==4.4.0",
    "hydra-core==1.3.8",
    "madmom-infer==0.2.0",
    "omegaconf==2.3.0",
)


def test_structure_layer_lock_pins_its_packages_with_hashes_and_nothing_of_the_image():
    blocks: list[list[str]] = []
    for line in STRUCTURE_LOCK.read_text(encoding="utf-8").splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        if line[0].isspace():
            blocks[-1].append(line.strip())
        else:
            blocks.append([line.strip()])
    heads = [block[0].rstrip(" \\") for block in blocks]
    assert heads == list(STRUCTURE_PINS)
    for block in blocks:
        assert any(line.startswith("--hash=sha256:") for line in block[1:]), block[0]
    names = {head.split("==")[0] for head in heads}
    default = {re.split(r"==| @ ", b[0])[0].lower() for b in lock_blocks()}
    assert not names & default
    assert not [n for n in names if re.match(r"^(torch|torchaudio|numpy|nvidia-.*|natten)$", n)]


def test_structure_layer_is_built_only_on_request_and_checked():
    text = (DOCKER / "Dockerfile").read_text(encoding="utf-8")
    assert re.search(r"^ARG STRUCTURE_MODEL=0$", text, re.M)
    block = layer_block(text, STRUCTURE_IF)
    assert "requirements-structure.lock" in block and "allin1_infer" in block
    assert "omegaconf.__file__" in block
    assert text.index(STRUCTURE_IF) < text.index("COPY pinned_models.py")
    rest = text[text.index(block) + len(block) :]
    assert re.match(r"\s*fi \\\n\s*&& rm /tmp/requirements-structure\.lock\n", rest)
    path = DOCKER / "pinned_models.py"
    spec = importlib.util.spec_from_file_location("pinned_models_for_structure", path)
    module = importlib.util.module_from_spec(spec)
    sys.modules["pinned_models_for_structure"] = module
    spec.loader.exec_module(module)
    layer = module.LAYERS["structure"]
    assert re.findall(r"^ENV FULLCAST_STRUCTURE_MODEL=(\S+)$", text, re.M) == [layer.path]
    assert layer.build_arg == "STRUCTURE_MODEL=1"
    lines = (DOCKER / ".dockerignore").read_text(encoding="utf-8").splitlines()
    assert "!requirements-structure.lock" in lines
