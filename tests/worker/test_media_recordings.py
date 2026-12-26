"""The media op ``media_recordings``: which parts of a source share a recording."""

from __future__ import annotations

import io
import json

import numpy as np

from fullcast.worker import media_recordings
from fullcast.worker.main import Channel, RequestContext, Worker
from fullcast.worker.protocol import (
    OPS,
    MediaRecordingsParams,
    RecordingMediaItem,
    RecordingsDone,
    RecordingsItem,
    from_dict,
    to_dict,
)

RATE = 16000


def noise(seconds: float, *, dull: bool = False, floor: float = 0.001, level: float = 0.3,
          seed: int = 0) -> np.ndarray:  # fmt: skip
    """Bursts of noise (half of each second) over a floor; ``dull``: a low-pass filter."""
    random = np.random.default_rng(seed)
    count = int(seconds * RATE)
    sound = random.standard_normal(count)
    if dull:
        sound = np.convolve(sound, np.ones(4) / 4, mode="same")
    gate = (np.arange(count) % RATE) < RATE // 2
    return level * (sound * gate + floor * random.standard_normal(count))


def request(tmp_path, items, **values) -> list[dict]:
    sink = io.BytesIO()
    worker = Worker(Channel(io.BytesIO(), sink), {}, root=tmp_path)
    settings = {"parts": 4, "min_part_seconds": 5.0, "link_db": 1.2, "floor_weight": 0.2,
                "join_db": 1.0, "join_floor_db": 6.0, **values}  # fmt: skip
    params = MediaRecordingsParams(tuple(items), **settings)
    load = lambda path: (SOUNDS[path.name], RATE)  # noqa: E731
    media_recordings.media_recordings(RequestContext(worker, "r1"), params, load=load)
    return [json.loads(line) for line in sink.getvalue().splitlines()]


SOUNDS: dict[str, np.ndarray] = {}


def measure(tmp_path, code: str, sound: np.ndarray, **values) -> RecordingMediaItem:
    SOUNDS[f"{code}.flac"] = sound
    (tmp_path / f"{code}.flac").write_bytes(b"x")
    item = RecordingsItem(code, "measure", f"{code}.json", audio=f"{code}.flac",
                          digest=f"d-{code}")  # fmt: skip
    events = request(tmp_path, [item], **values)
    assert not [e for e in events if e["type"] == "item_error"], events
    return RecordingMediaItem(f"s:{code}", f"{code}.json")


def group(tmp_path, media_items, **values) -> dict:
    item = RecordingsItem(
        "g", "group", "recordings.json", media_items=tuple(media_items), digest="all"
    )
    events = request(tmp_path, [item], **values)
    assert not [e for e in events if e["type"] == "item_error"], events
    return json.loads((tmp_path / "recordings.json").read_text(encoding="utf-8"))


def labels(record) -> list[str]:
    return [part["recording"] for part in record["parts"]]


def test_two_recordings_are_told_apart_and_the_longest_is_r1(tmp_path):
    one = measure(tmp_path, "e01", noise(40, seed=1))
    two = measure(tmp_path, "e02", noise(20, dull=True, floor=0.02, seed=2))
    record = group(tmp_path, [one, two])
    assert labels(record) == ["r1"] * 4 + ["r2"] * 4
    assert [r["id"] for r in record["recordings"]] == ["r1", "r2"]
    assert [r["seconds"] for r in record["recordings"]] == [40.0, 20.0]
    main, other = record["recordings"]
    assert main["distance"] < 0.5 < other["distance"] and other["floor"] > main["floor"] + 6
    assert record["inputs"] == "all"
    assert record["media_items"] == {"s:e01": "d-e01", "s:e02": "d-e02"}
    first = record["parts"][0]
    assert (first["media_item"], first["start"], first["end"]) == ("s:e01", 0.0, 10.0)
    # given the other way round, the longest is still r1
    assert [r["seconds"] for r in group(tmp_path, [two, one])["recordings"]] == [40.0, 20.0]


def test_a_change_in_the_middle_of_an_media_item_is_seen(tmp_path):
    sound = np.concatenate([noise(30, seed=1), noise(10, dull=True, floor=0.02, seed=2)])
    record = group(tmp_path, [measure(tmp_path, "e01", sound)])
    assert labels(record) == ["r1", "r1", "r1", "r2"]


def test_the_same_recording_at_another_level_is_one(tmp_path):
    one = measure(tmp_path, "e01", noise(20, seed=1))
    two = measure(tmp_path, "e02", noise(20, level=0.03, seed=2))
    record = group(tmp_path, [one, two])
    assert set(labels(record)) == {"r1"}


def test_a_near_part_joins_the_main_one_unless_its_floor_differs(tmp_path):
    one = measure(tmp_path, "e01", noise(40, seed=1))
    near = measure(tmp_path, "e02", noise(20, floor=0.004, seed=2))  # a floor about 12 dB up
    # a link so tight that every part is a group of its own: the main joins the near parts back
    together = group(tmp_path, [one], link_db=1e-6)
    assert set(labels(together)) == {"r1"}
    apart = group(tmp_path, [one, near], link_db=1e-6)
    assert set(labels(apart)[:4]) == {"r1"} and "r1" not in labels(apart)[4:]


def test_bands_above_nyquist_are_null_and_left_out_for_all(tmp_path):
    media_item = measure(tmp_path, "e01", noise(20, seed=1))
    spectrum = json.loads((tmp_path / media_item.spectrum).read_text(encoding="utf-8"))
    bands = spectrum["parts"][0]["bands"]
    assert bands[0] is not None and bands[-1] is None
    assert spectrum["track"] == "d-e01" and spectrum["cut"] == [4, 5.0]
    wider = json.loads((tmp_path / media_item.spectrum).read_text(encoding="utf-8"))
    for part in wider["parts"]:  # a media item measured on a wider track: the extra bands count not
        part["bands"] = [b if b is not None else 40.0 for b in part["bands"]]
    (tmp_path / "e02.json").write_text(json.dumps(wider), encoding="utf-8")
    record = group(tmp_path, [media_item, RecordingMediaItem("s:e02", "e02.json")])
    assert set(labels(record)) == {"r1"}


def test_silence_has_no_measure_and_stays_in_no_recording(tmp_path):
    sound = np.concatenate([noise(15, seed=1), np.zeros(5 * RATE)])
    media_item = measure(tmp_path, "e01", sound)
    record = group(tmp_path, [media_item])
    assert labels(record) == ["r1", "r1", "r1", ""]
    assert record["parts"][3]["distance"] is None and record["parts"][3]["floor"] is None
    nothing = group(tmp_path, [measure(tmp_path, "e02", np.zeros(10 * RATE))])
    assert nothing["recordings"] == [] and set(labels(nothing)) == {""}


def test_a_short_media_item_has_fewer_parts(tmp_path):
    for seconds, count in ((3, 1), (11, 2), (100, 4)):
        media_item = measure(tmp_path, "e01", noise(seconds))
        spectrum = json.loads((tmp_path / media_item.spectrum).read_text(encoding="utf-8"))
        assert len(spectrum["parts"]) == count, seconds
        assert spectrum["parts"][-1]["end"] == float(seconds)


def test_refusals_a_missing_file_and_a_file_outside_the_project(tmp_path):
    items = [
        RecordingsItem("a", "measure", "a.json", audio="nothing.flac", digest="d"),
        RecordingsItem("b", "measure", "../b.json", audio="nothing.flac", digest="d"),
        RecordingsItem(
            "c", "group", "c.json", media_items=(RecordingMediaItem("s:e01", "no.json"),)
        ),
        RecordingsItem("d", "group", "d.json"),
        RecordingsItem("e", "other", "e.json"),
    ]
    events = request(tmp_path, items)
    found = {e["item"]: e["code"] for e in events if e["type"] == "item_error"}
    assert found == {"a": "missing_file", "b": "bad_request", "c": "missing_file",
                     "d": "bad_request", "e": "bad_request"}  # fmt: skip


def test_the_op_needs_no_gpu_and_its_params_cross_the_wire():
    assert not OPS["media_recordings"].gpu
    item = RecordingsItem(
        "g", "group", "o.json", media_items=(RecordingMediaItem("s:e01", "a.json"),)
    )
    params = MediaRecordingsParams((item,), 4, 60.0, 1.2, 0.2, 1.0, 6.0)
    assert from_dict(MediaRecordingsParams, json.loads(json.dumps(to_dict(params)))) == params
    done = RecordingsDone("o.json", 4, 2)
    assert from_dict(RecordingsDone, to_dict(done)) == done
