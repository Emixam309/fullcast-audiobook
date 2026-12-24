"""Cache keys of takes, from content only.

A key that changes for nothing makes a whole volume again; a key that fails to change keeps
a wrong take. So the key holds everything that changes the sound, or which try of a line is
kept, and nothing else:

- the text sent, the carrier and the tag (a cut tag is stored, so a tag never shares a key
  with a plain take of the same text), and for a tag only, how it is cut and judged
  (``settings.TAG_CUT``: a new method makes every tag again, and no other take);
- the bytes of the reference, its transcript (left out for a timbre-only voice, which the
  engine hears without it), the LoRA's weights and its settings (``lora_config.json``
  parsed: paths and training-only values such as dropout are left out);
- cfg, steps, the seeds of the project and the rule that draws them, the retake number;
- how references are prepared (``settings.reference_preparation``: channels, loudness,
  limiter, silence added, preparation version; the same value names the prepared files),
  the engine and model identity, and ``KEY_VERSION``;
- what the take check (``quality.take_check``, ``quality.judge``) reads to choose the try
  it keeps: ``is_shout`` (pitch allowed up to 1.7 times the reference instead of 1.3),
  ``original`` (expected words, letters for the length check, whether the language is
  judged), the language (Whisper's language) and ``voice_peaks`` (the treble-break check,
  off for the narrator). The text and the carrier/tag are already in.

Never a path, a voice or file name, a segment id or a place in the book: moving the project
or renaming a reference keeps every key. Left out on purpose:

- ``max_sequences`` (lowered when the engine stalls, mid-volume);
- the voice name;
- the centre of the voice's references for the drift check: adding a reference to a voice
  would remake every take of it;
- the check's own thresholds: a better check does not remake a volume (ask a retake).

Retakes are numbered against ``line_key``: the line's own inputs only (with what the take
check reads), so that upgrading the engine, the key or the seeds never forgets a retake asked
by a person (``retakes``).

Hashing every reference and LoRA for each plan would be slow, so file hashes are cached by
path, size, modification time, change time and file id in ``build/cache/file_hashes.json``
(``fullcast plan --rehash`` ignores the cache). Paths are stored hashed: reference file names
are story information.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from fullcast import filememo
from fullcast.casting.needs import LORA_CONFIG
from fullcast.engine import settings
from fullcast.engine.settings import ENGINE_IDENTITY, KEY_VERSION, SEED_RULE_VERSION, TAG_CUT
from fullcast.spoilers import atomic_write_text

HASHES_FILE = Path("build") / "cache" / "file_hashes.json"
TAKES_DIR = Path("build") / "takes"
# Files of a LoRA folder that the engine loads; training state (optimizer, scheduler) is not.
LORA_WEIGHTS = (".safetensors", ".bin", ".ckpt", ".pt")
# Settings of lora_config.json used only while training.
LORA_TRAINING_ONLY = frozenset({"dropout"})
_CHUNK = 1 << 20


def _digest_of(inputs: dict[str, Any]) -> str:
    body = json.dumps(inputs, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(body.encode("utf-8")).hexdigest()[:32]


def line_key(
    *,
    text: str,
    carrier: str,
    tag_text: str,
    ref_sha: str,
    ref_text: str | None,
    lora_sha: str | None,
    steps: int,
    is_shout: bool,
    original: str,
    voice_peaks: bool,
) -> str:
    """The identity of a line for retakes: its own inputs only (module docstring), the
    take check's included: a line the check judges differently is another line."""
    return _digest_of(
        {
            "text": text,
            "carrier": carrier,
            "tag_text": tag_text,
            "ref": ref_sha,
            "ref_text": ref_text,
            "lora": lora_sha,
            "steps": steps,
            "is_shout": is_shout,
            "original": original,
            "voice_peaks": voice_peaks,
        }
    )


def take_key(
    *,
    text: str,
    ref_sha: str,
    ref_text: str | None,
    lora_sha: str | None,
    cfg: float,
    steps: int,
    timbre_only: bool,
    carrier: str,
    tag_text: str,
    seeds: tuple[int, ...],
    fallback_seeds: tuple[int, ...],
    retake: int,
    is_shout: bool,
    original: str,
    language: str,
    voice_peaks: bool,
) -> str:
    """32 hex digits from every input that changes the sound or the try kept (module
    docstring)."""
    inputs = {
        "key_version": KEY_VERSION,
        "engine": ENGINE_IDENTITY,
        "reference_preparation": settings.reference_preparation(),
        "seed_rule": SEED_RULE_VERSION,
        "seeds": list(seeds),
        "fallback_seeds": list(fallback_seeds),
        "text": text,
        "carrier": carrier,
        "tag_text": tag_text,
        "ref": ref_sha,
        "ref_text": None if timbre_only else ref_text,
        "timbre_only": timbre_only,
        "lora": lora_sha,
        "cfg": float(cfg),
        "steps": steps,
        "retake": retake,
        "is_shout": is_shout,
        "original": original,
        "language": language,
        "voice_peaks": voice_peaks,
    }
    if carrier and TAG_CUT is not None:
        # tags only: every other key stays as it was before the method entered the key
        inputs["tag_cut"] = TAG_CUT
    return _digest_of(inputs)


def take_path(project: Any, key: str) -> Path:
    """Where the kept audio of a take is stored."""
    return Path(project.root) / TAKES_DIR / f"{key}.wav"


def lora_settings(path: Path) -> Any:
    """The settings of ``lora_config.json`` that change the sound: the ``lora_config`` block
    (rank, alpha, enabled parts, target modules), without training-only values (dropout)
    nor anything that names a path (the base model's folder)."""
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return None  # cast check reports a LoRA without a readable config
    block = data.get("lora_config", data) if isinstance(data, dict) else data
    return _without_paths(block, top=True)


def _is_path(value: Any) -> bool:
    return isinstance(value, str) and ("/" in value or "\\" in value)


def _without_paths(value: Any, *, top: bool = False) -> Any:
    """``value`` without any string naming a path, at any depth (in lists and tables too),
    and, at the top of the block, without training-only settings."""
    if isinstance(value, dict):
        return {
            k: _without_paths(v)
            for k, v in value.items()
            if not (top and k in LORA_TRAINING_ONLY) and not _is_path(v)
        }
    if isinstance(value, list):
        return [_without_paths(v) for v in value if not _is_path(v)]
    return value


# digests made in a ``filememo.keeping`` block, for the life of the process: name -> entry
_KEPT: dict[str, list[Any]] = {}


class FileHashes:
    """SHA-256 of files, cached by path, size, modification and change time and file id in
    ``store`` (None: in memory only); ``rehash``: read every file again. Call ``save``.

    In a ``filememo.keeping`` block (the page's answers) the store is read, never written:
    what it lacks is kept in memory, and ``save`` does nothing."""

    def __init__(self, store: Path | None, *, rehash: bool = False) -> None:
        self.store = store
        self.rehash = rehash
        self.entries: dict[str, list[Any]] = {}
        self.changed = False
        self._loras: dict[Path, str] = {}
        self._names: dict[Path, tuple[Path, str]] = {}  # each path resolved once
        self._kept = _KEPT if filememo.active() else None
        if store is not None and store.is_file():
            try:
                data = json.loads(store.read_text(encoding="utf-8"))
                if isinstance(data, dict) and isinstance(data.get("files"), dict):
                    self.entries = data["files"]
            except (OSError, ValueError):
                self.entries = {}  # a broken cache is only a slower plan

    @classmethod
    def for_project(cls, project: Any, *, rehash: bool = False) -> FileHashes:
        return cls(Path(project.root) / HASHES_FILE, rehash=rehash)

    @staticmethod
    def _digest(path: Path) -> str:
        digest = hashlib.sha256()
        with path.open("rb") as handle:
            while block := handle.read(_CHUNK):
                digest.update(block)
        return digest.hexdigest()

    def file(self, path: Path) -> str:
        path = Path(path)
        if path not in self._names:
            found = path.resolve()
            self._names[path] = found, hashlib.sha256(str(found).encode("utf-8")).hexdigest()
        resolved, name = self._names[path]
        stat = resolved.stat()
        # a file replaced by another of the same size and time has another id or change time
        seen = [stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns, stat.st_ino]
        for entries in (self.entries, self._kept or {}):
            cached = entries.get(name)
            if not self.rehash and cached and cached[:4] == seen:
                return str(cached[4])
        digest = self._digest(resolved)
        if self._kept is not None:
            self._kept[name] = [*seen, digest]
            return digest
        self.entries[name] = [*seen, digest]
        self.changed = True
        return digest

    def lora(self, folder: Path) -> str:
        """The LoRA as the engine loads it: its settings (``lora_settings``) and the content
        of its weight files (not their names). Computed once per folder for this object."""
        if folder not in self._loras:
            weights = sorted(
                self.file(p) for p in folder.iterdir() if p.is_file() and p.suffix in LORA_WEIGHTS
            )
            listing = [lora_settings(folder / LORA_CONFIG), weights]
            body = json.dumps(listing, sort_keys=True).encode()
            self._loras[folder] = hashlib.sha256(body).hexdigest()
        return self._loras[folder]

    def save(self) -> None:
        if self.store is None or not self.changed:
            return
        body = json.dumps({"format": 1, "files": self.entries}, sort_keys=True)
        atomic_write_text(self.store, body + "\n")
        self.changed = False
