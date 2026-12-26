"""The media_voices op in mode row: row.tsv and centre.json from the prints of media_clips."""

import io
import json

import numpy as np
import pytest

from fullcast.worker import media_voices
from fullcast.worker.main import Channel, RequestContext, Worker
from fullcast.worker.protocol import (
    OPS,
    MediaVoicesParams,
    VoiceClip,
    VoicesDone,
    VoicesItem,
    from_dict,
    to_dict,
)

ROW = "build/media/dubs/dub/rows/spk-0001"


class Sink(io.BytesIO):
    def messages(self) -> list[dict]:
        return [json.loads(line) for line in self.getvalue().splitlines()]


@pytest.fixture
def worker(tmp_path):
    sink = Sink()
    yield Worker(Channel(io.BytesIO(), sink), {}, root=tmp_path), sink


def write_prints(tmp_path, name: str, count: int, seed: int, intruder: bool = False):
    rng = np.random.default_rng(seed)
    base, other = rng.normal(size=64), rng.normal(size=64)
    prints, clips = {}, []
    for k in range(count):
        cid = f"src_{name}_{k:07d}"
        prints[cid] = base + 0.1 * rng.normal(size=64)
        prints[f"{cid}#w"] = np.stack([prints[cid], prints[cid]])
        louder = k == 0
        clips.append(VoiceClip(cid, f"build/media/sources/src/{name}/emb.npz", f"src:{name}",
                               -10.0 if louder else -20.0 + 0.1 * k, 300.0 if louder else 200.0,
                               2500.0 if louder else 1500.0))  # fmt: skip
    if intruder:
        prints[f"src_{name}_0000099"] = other
        prints[f"src_{name}_0000099#w"] = np.zeros((0, 64))
        clips.append(VoiceClip(f"src_{name}_0000099", clips[0].embeddings, f"src:{name}",
                               -20.0, 200.0, 1500.0))  # fmt: skip
    path = tmp_path / clips[0].embeddings
    path.parent.mkdir(parents=True, exist_ok=True)
    np.savez(path, **prints)
    return clips


def item(clips, mode: str = "row", name: str = "spk-0001") -> VoicesItem:
    return VoicesItem(name, mode, tuple(clips), f"{ROW}/row.tsv", f"{ROW}/centre.json")


def run(worker, *items: VoicesItem) -> list[dict]:
    w, sink = worker
    media_voices.media_voices(RequestContext(w, "r1"), MediaVoicesParams(items, 0.6, 0.5, 0.25))
    return sink.messages()


def test_the_payloads_round_trip_and_the_op_needs_no_card():
    params = MediaVoicesParams((item([VoiceClip("c", "e.npz", "s:e01", -20.0, 0.0, 1.0)]),),
                               0.6, 0.5, 0.25)  # fmt: skip
    assert from_dict(MediaVoicesParams, json.loads(json.dumps(to_dict(params)))) == params
    assert not OPS["media_voices"].gpu


def test_a_row_writes_its_table_and_its_centres(worker, tmp_path):
    clips = write_prints(tmp_path, "e01", 6, 1, intruder=True) + write_prints(tmp_path, "e02", 4, 2)
    messages = run(worker, item(clips))
    done = [from_dict(VoicesDone, m["data"]) for m in messages if m["type"] == "result"]
    assert done == [VoicesDone(f"{ROW}/row.tsv", 11)]
    lines = (tmp_path / ROW / "row.tsv").read_text(encoding="utf-8").splitlines()
    assert lines[0].split("\t") == [
        "clip",
        "distance",
        "worst_window",
        "intensity",
        "level",
        "flags",
    ]
    rows = {line.split("\t")[0]: line.split("\t") for line in lines[1:]}
    assert "other_voice" in rows["src_e01_0000099"][5]
    assert rows["src_e01_0000000"][4] == "high" and float(rows["src_e01_0000000"][3]) > 1.0
    centre = json.loads((tmp_path / ROW / "centre.json").read_text(encoding="utf-8"))
    assert centre["format"] == 1 and centre["clips"] == 11 and centre["kept"] < 11
    assert set(centre["media_items"]) == {"src:e01", "src:e02"}
    assert not list(tmp_path.rglob("*.part"))


def test_a_missing_prints_file_fails_its_item_alone(worker, tmp_path):
    clips = write_prints(tmp_path, "e01", 4, 1)
    gone = [VoiceClip("x", "build/media/gone.npz", "src:e09", -20.0, 200.0, 1500.0)]
    messages = run(worker, item(gone, name="spk-0002"), item(clips))
    assert {m["item"]: m["code"] for m in messages if m["type"] == "item_error"} == {
        "spk-0002": "missing_file"
    }
    assert [m["item"] for m in messages if m["type"] == "result"] == ["spk-0001"]


def test_mode_groups_and_an_unknown_mode_are_refused(worker, tmp_path):
    clips = write_prints(tmp_path, "e01", 4, 1)
    messages = run(worker, item(clips, "groups", "g"), item(clips, "other", "o"))
    assert {m["item"]: m["code"] for m in messages if m["type"] == "item_error"} == {
        "g": "bad_request",
        "o": "bad_request",
    }
