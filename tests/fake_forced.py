"""The fake worker's answer to ``force_words`` (task G2): every word of every reading gets
the probability a test gives in ``FULLCAST_FAKE_FORCED`` (0.5 by default)."""

from __future__ import annotations

import os

from fullcast.worker import protocol


def fake_force_words(item) -> protocol.ForcedWords:
    probability = float(os.environ.get("FULLCAST_FAKE_FORCED", "0.5"))
    return protocol.ForcedWords(tuple(
        protocol.ForcedText(text, tuple(protocol.ForcedToken(" " + w, probability)
                                        for w in text.split()))
        for text in item.readings))  # fmt: skip
