"""The ``voice_distances`` op with stand-in models in a real child process: the judge's own
measure, and the print the host finds for the same references."""

import io
import json

import fake_models
import numpy as np

from fullcast.engine.keys import FileHashes
from fullcast.quality.signal import Sound
from fullcast.quality.voice_centre import centre_print
from fullcast.worker import checks
from fullcast.worker.main import Channel, RequestContext, Worker
from fullcast.worker.protocol import DistanceItem, DistanceParams, Voice, VoiceMeasured, from_dict


def test_takes_are_measured_against_the_centre_made_once_per_voice(tmp_path):
    for name, size in (("r1", 8000), ("r2", 24000), ("a", 16000), ("b", 30000), ("short", 1000)):
        (tmp_path / f"{name}.wav").write_bytes(bytes(size))
    read = []

    def reader(path):
        read.append(path.name)
        return Sound(np.zeros(path.stat().st_size, np.float32), 16000)

    out = io.BytesIO()
    worker = Worker(Channel(io.BytesIO(), out), {}, root=tmp_path)
    items = [("a", "Ilse"), ("b", "Ilse"), ("short", "Ilse"), ("gone", "Ilse"), ("a", "Brann")]
    params = DistanceParams(
        tuple(DistanceItem(f"i{n}", f"{a}.wav", v) for n, (a, v) in enumerate(items)),
        (Voice("Ilse", ("r1.wav", "r2.wav")), Voice("Brann", ())),
    )
    try:
        checks.voice_distances(RequestContext(worker, "r1"), params, reader=reader,
                               factory=fake_models.make)  # fmt: skip
    finally:
        worker.stop_engines()
    messages = {m["item"]: m for m in map(json.loads, out.getvalue().splitlines()) if "item" in m}
    assert read == ["r1.wav", "r2.wav", "a.wav", "b.wav", "short.wav"]
    found = [from_dict(VoiceMeasured, messages[f"i{n}"]["data"]).distances for n in range(3)]
    # the stand-in embeds a clip as (length, rate); the centre is the mean of the unit vectors
    units = [np.array([n, 16000.0]) / np.hypot(n, 16000.0) for n in (8000, 24000)]
    centre = np.mean(units, axis=0) / np.linalg.norm(np.mean(units, axis=0))
    whole = 1 - float(np.dot(np.array([16000.0, 16000.0]) / np.hypot(16000, 16000), centre))
    assert abs(found[0].whole - whole) < 1e-3 and found[0].seconds == 1.0
    assert found[1].worst_window >= found[1].whole and found[2] is None
    host = centre_print(FileHashes(None).file(tmp_path / f) for f in ("r2.wav", "r1.wav"))
    assert found[0].centre == found[1].centre == host
    assert messages["i3"]["code"] == messages["i4"]["code"] == "missing_file"
