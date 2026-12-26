"""The fake worker's answer to ``voice_distances``: fixed distances, with the true print of the
centre of the voice's references the request carries."""

from __future__ import annotations

from fullcast.engine.keys import FileHashes
from fullcast.quality.transcript import VoiceDistances
from fullcast.quality.voice_centre import centre_print
from fullcast.worker import protocol


def fake_distances(ctx, params, item) -> protocol.VoiceMeasured:
    (voice,) = [v for v in params.voices if v.name == item.voice]
    hashes = FileHashes(None)
    centre = centre_print(hashes.file(ctx.resolve(r)) for r in voice.references)
    return protocol.VoiceMeasured(VoiceDistances(0.31, 0.42, 1.0, centre))
