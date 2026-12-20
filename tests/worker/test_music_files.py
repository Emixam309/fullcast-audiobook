"""The music_probe op: tags, length and format of a track file, read with ffprobe (faked)."""

from __future__ import annotations

import io
import json

import pytest

from fullcast.worker import music_files
from fullcast.worker.main import Channel, RequestContext, Worker, default_handlers
from fullcast.worker.protocol import (
    OPS,
    MusicProbed,
    MusicProbeItem,
    MusicProbeParams,
    from_dict,
    to_dict,
)


class Sink(io.BytesIO):
    def messages(self) -> list[dict]:
        return [json.loads(line) for line in self.getvalue().splitlines()]


def ffprobe_json(seconds="61.500000", codec="flac", tags=None, stream_tags=None) -> dict:
    stream = {"codec_type": "audio", "codec_name": codec, "sample_rate": "44100", "channels": 2}
    if stream_tags:
        stream["tags"] = stream_tags
    data = {"streams": [{"codec_type": "video", "codec_name": "mjpeg"}, stream],
            "format": {"duration": seconds}}  # fmt: skip
    if tags:
        data["format"]["tags"] = tags
    return data


def run(tmp_path, items, probe):
    sink = Sink()
    worker = Worker(Channel(io.BytesIO(), sink), {}, root=tmp_path)
    music_files.music_probe(
        RequestContext(worker, "r1"), MusicProbeParams(tuple(items)), probe=probe
    )
    return {m["item"]: m for m in sink.messages() if m["type"] in ("result", "item_error")}


def test_duration_codec_and_tags(tmp_path):
    (tmp_path / "mill.flac").write_bytes(b"")
    (tmp_path / "song.opus").write_bytes(b"")
    answers = {
        "mill.flac": ffprobe_json(tags={"TITLE": "The Mill on the Hill", "Album": "Invented"}),
        "song.opus": ffprobe_json("12.25", "opus", stream_tags={"title": "A Made-up Song"}),
    }
    results = run(
        tmp_path,
        [MusicProbeItem("t0001", "mill.flac"), MusicProbeItem("t0002", "song.opus")],
        lambda path: answers[path.name],
    )
    mill = from_dict(MusicProbed, results["t0001"]["data"])
    assert mill == MusicProbed(61.5, "flac", 44100, 2, "The Mill on the Hill", "Invented")
    song = from_dict(MusicProbed, results["t0002"]["data"])
    assert (song.seconds, song.codec, song.title, song.album) == (
        12.25,
        "opus",
        "A Made-up Song",
        "",
    )


def test_a_missing_file_fails_its_own_item_only(tmp_path):
    (tmp_path / "here.flac").write_bytes(b"")
    results = run(
        tmp_path,
        [MusicProbeItem("t0001", "gone.flac"), MusicProbeItem("t0002", "here.flac")],
        lambda path: ffprobe_json(),
    )
    assert results["t0001"]["type"] == "item_error"
    assert results["t0001"]["code"] == "missing_file"
    assert results["t0002"]["type"] == "result"


def test_an_unreadable_file_fails_its_own_item(tmp_path):
    (tmp_path / "bad.flac").write_bytes(b"")
    (tmp_path / "good.flac").write_bytes(b"")

    def probe(path):
        if path.name == "bad.flac":
            raise RuntimeError("ffprobe failed")
        return ffprobe_json()

    results = run(
        tmp_path, [MusicProbeItem("t0001", "bad.flac"), MusicProbeItem("t0002", "good.flac")], probe
    )
    assert results["t0001"]["code"] == "failed"
    assert results["t0002"]["type"] == "result"
    no_audio = run(tmp_path, [MusicProbeItem("t0003", "good.flac")], lambda p: {"streams": []})
    assert no_audio["t0003"]["code"] == "failed"


def test_the_op_needs_no_gpu_and_round_trips():
    spec = OPS["music_probe"]
    assert (spec.params, spec.result, spec.gpu) == (MusicProbeParams, MusicProbed, False)
    params = MusicProbeParams((MusicProbeItem("t0001", "/mnt/external/0/mill.flac"),))
    assert from_dict(MusicProbeParams, json.loads(json.dumps(to_dict(params)))) == params
    assert [spec.key(i) for i in spec.items(params)] == ["t0001"]
    result = MusicProbed(1.0, "mp3", 48000, 1)
    assert from_dict(MusicProbed, json.loads(json.dumps(to_dict(result)))) == result


def test_the_worker_serves_it():
    assert default_handlers()["music_probe"].__name__ == "music_probe"


@pytest.mark.parametrize("op", [op for op in OPS if op.startswith("music_")])
def test_every_music_op_is_served(op):
    assert op in default_handlers()
