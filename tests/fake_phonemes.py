"""The fake worker's answer to ``phonemes``: ``a b`` for every item, unless a test chooses in
``FULLCAST_FAKE_PHONEMES``: symbols separated by spaces (every item), or a JSON object of such
strings by item id (``"*"`` for the others). The scenario ``no-phonemes`` of ``fake_worker``
refuses as an engine image without the model does."""

from __future__ import annotations

import json
import os

from fullcast.quality.phonemes import Phoneme
from fullcast.worker import protocol


def fake_phonemes(item) -> protocol.PhonemesHeard:
    chosen = os.environ.get("FULLCAST_FAKE_PHONEMES", "a b")
    if chosen.startswith("{"):
        by_id = json.loads(chosen)
        chosen = by_id.get(item.id, by_id.get("*", "a b"))
    return protocol.PhonemesHeard(tuple(
        Phoneme(symbol, round(n * 0.02, 3), round((n + 1) * 0.02, 3))
        for n, symbol in enumerate(chosen.split())))  # fmt: skip
