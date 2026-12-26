"""Which references a voice's distances were measured against.

The voice of a take is compared with the centre of its voice's references
(``quality.voice_drift``). Distances to two centres do not compare, so each stored measure
(``quality.transcript.VoiceDistances``) carries the print of its centre: it changes when a
reference is added, removed or replaced, and for nothing else (not a name, a path, an order).

The worker makes the print from the files it embeds, the host from the voice's references in
the cast: the same files, hashed the same way (``engine.keys.FileHashes``), give the same
print. Standard library only.
"""

from __future__ import annotations

import hashlib
from collections.abc import Iterable
from pathlib import Path
from typing import Any


def reference_files(cast: Any, voice: str) -> list[Path]:
    """The reference files of ``voice`` in ``cast`` that its centre is made of: each once,
    those absent left out (empty: a voice not in the cast, or without a reference)."""
    found = cast.voices.get(voice)
    if found is None:
        return []
    return [f for f in sorted({cast.ref_path(r) for r in found.refs.values()}) if f.is_file()]


def centre_print(shas: Iterable[str]) -> str:
    """The print of the centre of references of these content hashes, in any order; "" for
    none."""
    shas = sorted(shas)
    return hashlib.sha256("\n".join(shas).encode("ascii")).hexdigest()[:16] if shas else ""


def current_print(cast: Any, voice: str, hashes: Any) -> str:
    """The print of the centre ``voice`` has now, from its files (``hashes``:
    ``engine.keys.FileHashes``); "" when no reference is present."""
    return centre_print(hashes.file(f) for f in reference_files(cast, voice))
