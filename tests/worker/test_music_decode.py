"""The music_decode op: a track file to the canonical decoding, and the digest of its samples
(ffmpeg and the reading of the FLAC faked)."""

from __future__ import annotations

import hashlib
import io
import json
import struct

import numpy as np
import pytest

from fullcast.worker import music_files
from fullcast.worker.main import Channel, RequestContext, Worker, default_handlers
from fullcast.worker.protocol import (
    OPS,
    MusicDecoded,
    MusicDecodeItem,
    MusicDecodeParams,
    from_dict,
    to_dict,
)

KNOWN = np.array([[1, -1], [256, -32768], [32767, 0]], dtype=np.int16)


class Sink(io.BytesIO):
    def messages(self) -> list[dict]:
        return [json.loads(line) for line in self.getvalue().splitlines()]


def test_pcm_sha256_is_the_digest_of_the_interleaved_little_endian_integers():
    body = struct.pack("<6h", 1, -1, 256, -32768, 32767, 0)
    assert music_files.pcm_sha256(KNOWN) == hashlib.sha256(body).hexdigest()


def test_pcm_sha256_does_not_depend_on_the_layout_that_holds_the_samples():
    big_endian = KNOWN.astype(">i2")
    by_column = np.asfortranarray(KNOWN)
    assert music_files.pcm_sha256(big_endian) == music_files.pcm_sha256(KNOWN)
    assert music_files.pcm_sha256(by_column) == music_files.pcm_sha256(KNOWN)


def test_pcm_sha256_takes_16_bit_integers_only():
    with pytest.raises(ValueError):
        music_files.pcm_sha256(KNOWN.astype(np.float32))


class FakeFfmpeg:
    """Writes some bytes where it is told; remembers where."""

    def __init__(self, fail: set[str] = frozenset()) -> None:
        self.calls: list[tuple[str, str]] = []
        self.fail = fail

    def __call__(self, source, output) -> None:
        self.calls.append((source.name, output.name))
        output.write_bytes(b"fLaC partial")
        if source.name in self.fail:
            raise RuntimeError("ffmpeg ended with code 1")


def run(tmp_path, items, decode, read=lambda path: KNOWN):
    sink = Sink()
    worker = Worker(Channel(io.BytesIO(), sink), {}, root=tmp_path)
    music_files.music_decode(
        RequestContext(worker, "r1"), MusicDecodeParams(tuple(items)), decode=decode, read=read
    )
    return {m["item"]: m for m in sink.messages() if m["type"] in ("result", "item_error")}


def test_the_result_gives_the_format_the_length_and_the_digest(tmp_path):
    (tmp_path / "mill.mp3").write_bytes(b"ID3")
    decode = FakeFfmpeg()
    results = run(
        tmp_path,
        [MusicDecodeItem("t0001", "mill.mp3", "build/music/decoded/t0001.flac")],
        decode,
    )
    decoded = from_dict(MusicDecoded, results["t0001"]["data"])
    assert decoded == MusicDecoded(
        "build/music/decoded/t0001.flac", 48000, 2, 16, 3, music_files.pcm_sha256(KNOWN)
    )
    final = tmp_path / "build/music/decoded/t0001.flac"
    assert final.read_bytes() == b"fLaC partial"
    (call,) = decode.calls
    assert call[0] == "mill.mp3" and call[1].endswith(".part")  # written aside, then renamed
    assert [p.name for p in final.parent.iterdir()] == ["t0001.flac"]


def test_a_failed_decoding_leaves_no_file(tmp_path):
    (tmp_path / "bad.ogg").write_bytes(b"OggS")
    (tmp_path / "good.flac").write_bytes(b"fLaC")
    results = run(
        tmp_path,
        [
            MusicDecodeItem("t0001", "bad.ogg", "out/t0001.flac"),
            MusicDecodeItem("t0002", "good.flac", "out/t0002.flac"),
        ],
        FakeFfmpeg(fail={"bad.ogg"}),
    )
    assert results["t0001"]["type"] == "item_error"
    assert results["t0001"]["code"] == "failed"
    assert results["t0002"]["type"] == "result"
    assert sorted(p.name for p in (tmp_path / "out").iterdir()) == ["t0002.flac"]


def test_samples_of_another_shape_fail_and_leave_no_file(tmp_path):
    (tmp_path / "mono.wav").write_bytes(b"RIFF")
    results = run(
        tmp_path,
        [MusicDecodeItem("t0001", "mono.wav", "out/t0001.flac")],
        FakeFfmpeg(),
        read=lambda path: np.zeros((4, 1), dtype=np.int16),
    )
    assert results["t0001"]["code"] == "failed"
    assert list((tmp_path / "out").iterdir()) == []


def test_a_missing_source_fails_its_own_item_only(tmp_path):
    (tmp_path / "here.flac").write_bytes(b"fLaC")
    decode = FakeFfmpeg()
    results = run(
        tmp_path,
        [
            MusicDecodeItem("t0001", "gone.flac", "out/t0001.flac"),
            MusicDecodeItem("t0002", "here.flac", "out/t0002.flac"),
        ],
        decode,
    )
    assert results["t0001"]["type"] == "item_error"
    assert results["t0001"]["code"] == "missing_file"
    assert results["t0002"]["type"] == "result"
    assert [c[0] for c in decode.calls] == ["here.flac"]


def test_the_op_is_declared_without_gpu_and_handled():
    spec = OPS["music_decode"]
    assert spec.gpu is False
    params = MusicDecodeParams((MusicDecodeItem("t0001", "a.flac", "b.flac"),))
    assert [spec.key(i) for i in spec.items(params)] == ["t0001"]
    assert from_dict(MusicDecodeParams, to_dict(params)) == params
    assert "music_decode" in default_handlers()
