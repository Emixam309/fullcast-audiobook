"""The media_voices op in mode groups: voices nobody is named for, clustered by likeness."""

import io
import json

import numpy as np
import pytest

from fullcast.worker import media_voices
from fullcast.worker.main import Channel, RequestContext, Worker
from fullcast.worker.protocol import MediaVoicesParams, VoiceClip, VoicesDone, VoicesItem, from_dict

OUT = "build/media/dubs/dub/groups.json"
LINK = 0.45


class Sink(io.BytesIO):
    def messages(self) -> list[dict]:
        return [json.loads(line) for line in self.getvalue().splitlines()]


@pytest.fixture
def worker(tmp_path):
    sink = Sink()
    yield Worker(Channel(io.BytesIO(), sink), {}, root=tmp_path), sink


BASES, _ = np.linalg.qr(np.random.default_rng(0).normal(size=(64, 4)))
BASES = BASES.T  # four well-separated voice directions


def write_episode(tmp_path, name: str, per_voice: int, seed: int, voices=(0, 1, 2)):
    """Clips of three voices in one episode; one ``.npz`` per episode."""
    rng = np.random.default_rng(seed)
    embeddings = f"build/media/sources/src/{name}/emb.npz"
    prints, clips = {}, []
    for voice in voices:
        for k in range(per_voice):
            cid = f"src_{name}_{voice}{k:06d}"
            prints[cid] = BASES[voice] + 0.05 * rng.normal(size=64)
            clips.append(VoiceClip(cid, embeddings, f"src:{name}", -20.0, 200.0, 1500.0))
    path = tmp_path / embeddings
    path.parent.mkdir(parents=True, exist_ok=True)
    np.savez(path, **prints)
    return clips


def run(worker, *items: VoicesItem) -> list[dict]:
    w, sink = worker
    media_voices.media_voices(RequestContext(w, "r1"), MediaVoicesParams(items, 0.6, 0.5, 0.25))
    return sink.messages()


def groups_item(clips, loose=(), known="", link=LINK, name="dub") -> VoicesItem:
    return VoicesItem(name, "groups", tuple(clips), OUT, known=known, link=link, loose=tuple(loose))


def test_three_unnamed_voices_give_three_groups_and_loose_clips_attach(worker, tmp_path):
    clips = write_episode(tmp_path, "e01", 4, 1) + write_episode(tmp_path, "e02", 3, 2)
    short = write_episode(tmp_path, "e03", 1, 3, voices=(1, 3))  # voice 3 is nobody's
    messages = run(worker, groups_item(clips, loose=short))
    done = [from_dict(VoicesDone, m["data"]) for m in messages if m["type"] == "result"]
    assert done == [VoicesDone(OUT, len(clips), 3)]
    record = json.loads((tmp_path / OUT).read_text(encoding="utf-8"))
    assert record["format"] == 1 and len(record["clusters"]) == 3
    by_voice = {c["clips"][0].split("_")[2][0]: c for c in record["clusters"]}
    assert set(by_voice) == {"0", "1", "2"}
    for voice, cluster in by_voice.items():
        assert {cid.split("_")[2][0] for cid in cluster["clips"]} == {voice}
        assert cluster["episodes"] == {"src:e01": 4, "src:e02": 3}
        assert len(cluster["distances"]) == 7 and max(cluster["distances"]) < LINK
        assert cluster["nearest"] == []
    assert by_voice["1"]["loose"] == [short[0].id]
    assert not by_voice["0"]["loose"] and not by_voice["2"]["loose"]
    assert not list(tmp_path.rglob("*.part"))


def test_each_group_lists_its_two_nearest_known_centres(worker, tmp_path):
    clips = write_episode(tmp_path, "e01", 4, 1)
    known = {"group-0007": BASES[0].tolist(), "group-0009": BASES[1].tolist()}
    (tmp_path / "media").mkdir()
    (tmp_path / "media" / "known.json").write_text(json.dumps(known), encoding="utf-8")
    run(worker, groups_item(clips, known="media/known.json"))
    record = json.loads((tmp_path / OUT).read_text(encoding="utf-8"))
    for cluster in record["clusters"]:
        assert len(cluster["nearest"]) == 2
        assert cluster["nearest"][0][1] <= cluster["nearest"][1][1]
    first = {c["clips"][0][8]: c["nearest"][0][0] for c in record["clusters"]}
    assert first["0"] == "group-0007" and first["1"] == "group-0009"


def test_a_missing_prints_file_fails_its_item_alone(worker, tmp_path):
    clips = write_episode(tmp_path, "e01", 2, 1)
    gone = [VoiceClip("x", "build/media/gone.npz", "src:e09", -20.0, 200.0, 1500.0)]
    messages = run(worker, groups_item(gone, name="lost"), groups_item(clips))
    assert {m["item"]: m["code"] for m in messages if m["type"] == "item_error"} == {
        "lost": "missing_file"
    }
    assert [m["item"] for m in messages if m["type"] == "result"] == ["dub"]


def test_groups_with_a_link_of_zero_are_refused(worker, tmp_path):
    clips = write_episode(tmp_path, "e01", 2, 1)
    messages = run(worker, groups_item(clips, link=0.0))
    assert [m["code"] for m in messages if m["type"] == "item_error"] == ["bad_request"]
    assert not (tmp_path / OUT).exists()
