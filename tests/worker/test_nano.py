"""The engine identity check and the stored audio format (no engine, no GPU)."""

import numpy as np
import pytest

from fullcast.engine import cache, nano, settings
from fullcast.engine.wav import read_wav, wav_bytes

PATCH = """--- a/pkg/mod.py
+++ b/pkg/mod.py
@@ -1,2 +1,3 @@
 def f():
+    return 2
     pass
"""


@pytest.fixture
def image(tmp_path, monkeypatch):
    patches = tmp_path / "patches"
    patches.mkdir()
    site = tmp_path / "site"
    (site / "pkg").mkdir(parents=True)
    (site / "pkg" / "mod.py").write_text("def f():\n    return 2\n    pass\n")
    (patches / "one.patch").write_text(PATCH)
    monkeypatch.setattr(nano, "ENGINE_PATCHES", {"one": settings.file_sha(patches / "one.patch")})
    return patches, site


def test_the_image_of_the_keys_passes(image):
    patches, site = image
    assert nano.identity_problems("32279effe8c19989596f05d353d1447f51d9e915", "2.0.4",
                                  patches, site) == []  # fmt: skip


def test_another_model_revision_or_engine_version_is_named(image):
    patches, site = image
    problems = nano.identity_problems("0" * 40, "2.0.5", patches, site)
    assert any("model revision" in p for p in problems)
    assert any("2.0.5" in p for p in problems)


def test_a_patch_not_applied_or_missing_is_named(image):
    patches, site = image
    (site / "pkg" / "mod.py").write_text("def f():\n    pass\n")
    assert nano.identity_problems(settings.ENGINE_MODEL_REVISION, "2.0.4", patches, site) == [
        "patch one is not applied to pkg/mod.py"
    ]
    (patches / "one.patch").unlink()
    assert nano.identity_problems(settings.ENGINE_MODEL_REVISION, "2.0.4", patches, site) == [
        "patch one is not in the image"
    ]


def test_the_identity_of_the_keys_is_made_of_what_is_checked():
    identity = settings.ENGINE_IDENTITY
    assert settings.ENGINE_MODEL_REVISION in identity
    assert settings.ENGINE_PACKAGE_VERSION in identity


def test_the_real_patches_name_their_files():
    from pathlib import Path

    folder = Path(__file__).resolve().parents[2] / "docker" / "patches"
    for name in settings.ENGINE_PATCHES:
        lines = nano.added_lines((folder / f"{name}.patch").read_text(encoding="utf-8"))
        assert lines and all(target.startswith("nanovllm_voxcpm/") for target in lines)


def test_takes_are_stored_as_float_samples_without_loss(tmp_path):
    samples = np.array([0.0, 0.123456789, -1.5, 1e-7], dtype=np.float32)
    path = tmp_path / "t.wav"
    path.write_bytes(wav_bytes(samples, 48000))
    back, rate = read_wav(path)
    assert rate == 48000 and np.array_equal(back, samples)


def test_a_prepared_reference_changes_name_with_its_preparation(monkeypatch):
    before = cache.reference_digest("abc")
    monkeypatch.setattr(settings, "REFERENCE_SILENCE_SECONDS", 0.5)
    assert cache.reference_digest("abc") != before
    monkeypatch.setattr(cache, "ENGINE_IDENTITY", "another engine")
    assert cache.reference_digest("abc") != before


def test_a_reference_is_mono_level_and_ends_in_silence():
    pytest.importorskip("pyloudnorm")
    from fullcast.engine.refs import prepared_samples

    rate = 16000
    tone = 0.05 * np.sin(np.linspace(0, 2000, 3 * rate)).astype(np.float32)
    out = prepared_samples(np.stack([tone, tone], axis=1), rate)
    assert out.ndim == 1 and len(out) == 3 * rate + int(0.4 * rate)
    assert not out[-int(0.4 * rate) :].any()
    assert np.abs(out).max() <= 1.0


# -- fix round 1 ------------------------------------------------------------------------------


def test_the_identity_names_every_patch_with_its_content():
    # one patch name was hardcoded: the second patch, or a patch's content, changed no key
    base = settings.engine_identity({"a": "1" * 64})
    assert settings.engine_identity({"a": "1" * 64, "b": "2" * 64}) != base  # added
    assert settings.engine_identity({}) != base  # removed
    assert settings.engine_identity({"a": "3" * 64}) != base  # changed
    assert settings.ENGINE_IDENTITY == settings.engine_identity(settings.ENGINE_PATCHES)
    for name in settings.ENGINE_PATCHES:
        assert name in settings.ENGINE_IDENTITY


def test_the_patch_hashes_of_the_identity_are_those_of_the_docker_files():
    # a patch edited in docker/ without its hash here would make other audio under old keys
    from pathlib import Path

    folder = Path(__file__).resolve().parents[2] / "docker" / "patches"
    found = {p.stem: settings.file_sha(p) for p in folder.glob("*.patch")}
    assert found == settings.ENGINE_PATCHES


def test_the_image_check_fails_on_a_patch_file_that_differs(image):
    patches, site = image
    (patches / "one.patch").write_text(PATCH + "\n")
    problems = nano.identity_problems(settings.ENGINE_MODEL_REVISION, "2.0.4", patches, site)
    assert problems == ["patch one in the image differs from the one the keys name"]


def test_a_new_preparation_of_references_renames_them(monkeypatch):
    before = cache.reference_digest("abc")
    monkeypatch.setattr(settings, "REFERENCE_PREPARATION_VERSION", 2)
    assert cache.reference_digest("abc") != before


class HangingEncoder:
    def __init__(self, log, hang_at):
        self.log = log
        self.hang_at = hang_at
        self.count = 0

    async def wait_for_ready(self):
        self.log.append("ready")

    async def encode_latents(self, data, kind):
        import asyncio

        self.count += 1
        if self.count == self.hang_at:
            await asyncio.sleep(3600)
        return b"latents"

    async def stop(self):
        self.log.append("stopped")


def test_a_hanging_reference_encoder_is_stopped_on_its_timeout(tmp_path):
    # one 900 s timeout covered everything, and on timeout the encoder was never stopped
    log = []
    wavs = [tmp_path / f"{n}.wav" for n in range(3)]
    for wav in wavs:
        wav.write_bytes(b"x")
    targets = [tmp_path / f"{n}.latents" for n in range(3)]
    with pytest.raises(TimeoutError):
        nano.encode_references("model", wavs, targets, open_encoder=lambda: HangingEncoder(log, 2),
                               encode_timeout=0.3)  # fmt: skip
    assert log == ["ready", "stopped"]
    assert targets[0].is_file() and not targets[1].exists()


def test_a_lora_folder_whose_settings_the_engine_cannot_use_is_named(tmp_path):
    assert nano.lora_problem(tmp_path) == "lora_config.json cannot be read (FileNotFoundError)"
    (tmp_path / "lora_config.json").write_text('{"lora_config": {"r": 0}}')
    assert nano.lora_problem(tmp_path) == "lora_config.json has no rank r"
    (tmp_path / "lora_config.json").write_text('{"lora_config": {"r": 8, "target_modules_lm": 3}}')
    assert "target_modules_lm" in nano.lora_problem(tmp_path)
    (tmp_path / "lora_config.json").write_text('{"lora_config": {"r": 8}}')
    assert nano.lora_problem(tmp_path) is None


class Pool:
    """nano-vllm's async server pool as the synthesis engine drives it (no process)."""

    async def wait_for_ready(self):
        pass

    async def get_model_info(self):
        return {"output_sample_rate": 48000}

    async def stop(self):
        pass


def test_a_stopped_synthesis_engine_lets_its_server_go(monkeypatch):
    # its server owns the two queues (six semaphores) the engine library makes in the worker:
    # still held when the worker ends, the resource tracker reports them leaked
    import gc
    import sys
    import types
    import weakref

    made = []
    module = types.ModuleType("nanovllm_voxcpm")

    def from_pretrained(**settings):
        made.append(Pool())
        return made[-1]

    module.VoxCPM = types.SimpleNamespace(from_pretrained=from_pretrained)
    monkeypatch.setitem(sys.modules, "nanovllm_voxcpm", module)
    engine = nano.NanoEngine("model", 10, 2)
    server = weakref.ref(made.pop())
    engine.stop()
    gc.collect()
    assert server() is None and not engine.alive


def test_a_take_asked_of_a_stopped_engine_says_the_engine_stopped(monkeypatch):
    import sys
    import types

    module = types.ModuleType("nanovllm_voxcpm")
    module.VoxCPM = types.SimpleNamespace(from_pretrained=lambda **settings: Pool())
    monkeypatch.setitem(sys.modules, "nanovllm_voxcpm", module)
    engine = nano.NanoEngine("model", 10, 2)
    engine.stop()
    request = nano.SpeechRequest("Text.", b"latents", None, None, 42, 2.0)
    with pytest.raises(RuntimeError, match="synthesis engine stopped"):
        engine.generate(request).result(5)


def test_cancel_between_references(tmp_path):
    wav = tmp_path / "voice.wav"
    wav.write_bytes(b"x")
    encoder = HangingEncoder([], 99)
    targets = [tmp_path / "a", tmp_path / "b"]
    nano.encode_references(
        "model",
        [wav, wav],
        targets,
        open_encoder=lambda: encoder,
        cancelled=lambda: encoder.count > 0,
    )
    assert targets[0].exists() and not targets[1].exists()
    assert encoder.log == ["ready", "stopped"]
