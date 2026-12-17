"""Host-side checks of the engine image files (no Docker, no GPU)."""

import re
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
        "pip install --no-cache-dir --no-deps --require-hashes -r /tmp/requirements.lock \\"
    ]


def test_dockerfile_fails_when_the_patch_no_longer_applies():
    text = (DOCKER / "Dockerfile").read_text(encoding="utf-8")
    assert "sha256sum --check --strict" in text and SHRINK_FILE in text
    assert "--fuzz=0" in text and "--forward" in text
    assert "|| true" not in text
