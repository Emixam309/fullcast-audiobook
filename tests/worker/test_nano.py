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
    monkeypatch.setattr(nano, "ENGINE_PATCHES", ("one",))
    (patches / "one.patch").write_text(PATCH)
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
    monkeypatch.setattr(cache, "REFERENCE_SILENCE_SECONDS", 0.5)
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
