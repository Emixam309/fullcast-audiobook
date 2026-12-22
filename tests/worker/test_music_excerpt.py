"""The music_excerpt and music_vocals handlers, on a made-up context (no ffmpeg)."""

from __future__ import annotations

from pathlib import Path

import numpy as np

from fullcast.worker import music_excerpt as me
from fullcast.worker import music_vocals as mv
from fullcast.worker.protocol import (
    MusicExcerptItem,
    MusicExcerptParams,
    MusicVocalsItem,
    MusicVocalsParams,
)


class Ctx:
    cancelled = False

    def __init__(self, root: Path) -> None:
        self.root, self.results, self.errors = root, {}, {}

    def resolve(self, path: str) -> Path:
        return self.root / path

    def progress(self, done: int, total: int) -> None:
        pass

    def item_error(self, item: str, code: str, text: str) -> None:
        self.errors[item] = code

    def result(self, item: str, data) -> None:
        self.results[item] = data


def test_an_excerpt_is_cut_and_a_missing_source_is_said(tmp_path):
    (tmp_path / "e01.flac").write_bytes(b"fLaC")
    cuts = []

    def cut(source, output, start, end):
        cuts.append((source.name, output.name, start, end))

    a = MusicExcerptItem("a", "e01.flac", "out/a.flac", 12.0, 40.0)
    b = MusicExcerptItem("b", "gone.flac", "out/b.flac", 0.0, 1.0)
    params = MusicExcerptParams((a, b))
    ctx = Ctx(tmp_path)
    me.music_excerpt(ctx, params, cut=cut)
    assert cuts == [("e01.flac", "a.flac", 12.0, 40.0)]
    assert ctx.results["a"].seconds == 28.0 and ctx.errors == {"b": "missing_file"}


def test_the_vocals_op_gives_the_share_and_the_runs_without_singing(tmp_path):
    for name in ("t1.flac", "t1.voice.flac"):
        (tmp_path / name).write_bytes(b"fLaC")
    rate = mv.LEVEL_RATE
    t = np.arange(10 * rate) / rate
    mix = (0.5 * np.sin(2 * np.pi * 220 * t)).astype(np.float32)
    voice = mix * (t >= 4.25)  # sung from 4.25 s: the share is counted on frames

    def read(path, at_rate):
        return voice if path.name.endswith("voice.flac") else mix

    ctx = Ctx(tmp_path)
    mv.music_vocals(ctx, MusicVocalsParams((MusicVocalsItem("t1", "t1.flac", "t1.voice.flac"),)),
                    read=read)  # fmt: skip
    done = ctx.results["t1"]
    assert done.seconds == 10.0 and done.voice_share == 0.575  # 23 of 40 frames
    assert [(r.start, r.end) for r in done.vocal_free] == [(0.0, 4.25)]
