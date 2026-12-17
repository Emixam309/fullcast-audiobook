"""Models used by the engine image, pinned to exact Hugging Face revisions.

Nothing is baked into the image: each model is downloaded on first use into the model cache
(a Docker volume mounted at /models by default) at the revision below, then reused offline.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

DEFAULT_CACHE = Path("/models")


@dataclass(frozen=True)
class PinnedModel:
    repo_id: str
    revision: str
    license: str
    # Only these files are fetched (None: the whole repository).
    allow_patterns: tuple[str, ...] | None = None


MODELS = {
    # Speech synthesis.
    "voxcpm2": PinnedModel(
        "openbmb/VoxCPM2", "32279effe8c19989596f05d353d1447f51d9e915", "Apache-2.0"
    ),
    # Transcription for quality control (CTranslate2 conversion of Whisper large-v3-turbo).
    # The repository moved from mobiuslabsgmbh/ to dropbox-dash/; the revision is unchanged.
    "whisper": PinnedModel(
        "dropbox-dash/faster-whisper-large-v3-turbo",
        "0a363e9161cbc7ed1431c9597a8ceaf0c4f78fcf",
        "MIT",
    ),
    # Speaker embeddings (voice similarity).
    "ecapa": PinnedModel(
        "speechbrain/spkrec-ecapa-voxceleb",
        "0f99f2d0ebe89ac095bcc5903c4dd8f72b367286",
        "Apache-2.0",
        allow_patterns=("hyperparams.yaml", "*.ckpt", "label_encoder.txt"),
    ),
}


def resolve(name: str, cache_dir: Path = DEFAULT_CACHE, override: str | None = None) -> str:
    """Local directory of a pinned model, downloaded into ``cache_dir`` on first use.

    ``override`` (a local directory) bypasses the cache, for models already on disk.
    """
    if override:
        if not Path(override).is_dir():
            raise FileNotFoundError(f"model directory not found: {override}")
        return override
    from huggingface_hub import snapshot_download

    model = MODELS[name]
    return snapshot_download(
        model.repo_id,
        revision=model.revision,
        cache_dir=str(cache_dir),
        allow_patterns=list(model.allow_patterns) if model.allow_patterns else None,
    )
