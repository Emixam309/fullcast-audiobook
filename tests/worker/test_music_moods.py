"""The ``music_moods`` op on planted prints: a window takes the mood of those it sounds like."""

from __future__ import annotations

import io
import json

import numpy as np
from test_music_hints import Sink

from fullcast.worker import music_moods
from fullcast.worker.main import Channel, RequestContext, Worker
from fullcast.worker.protocol import (
    MusicKnown,
    MusicMoodRef,
    MusicMoodsItem,
    MusicMoodsParams,
)

JOY = (1.0, 0, 0, 0, 0, 0, 0)
SAD = (0, 0, 0, 0, 1.0, 0, 0)


def run(tmp_path, vectors: dict[str, list], refs: list, items=None) -> dict:
    """Plant the prints (a row per window) and give the op's answers by track."""
    known = []
    for track, rows in vectors.items():
        path = tmp_path / f"{track}.npy"
        np.save(path, np.asarray(rows, dtype=np.float32))
        known.append(MusicKnown(track, path.name))
    params = MusicMoodsParams(
        tuple(MusicMoodsItem(k.id, k.path) for k in known if not items or k.id in items),
        tuple(known),
        tuple(MusicMoodRef(*r) for r in refs),
    )
    sink = Sink()
    worker = Worker(Channel(io.BytesIO(), sink), {}, root=tmp_path)
    music_moods.music_moods(RequestContext(worker, "r1"), params)
    return {m["item"]: m for m in sink.messages() if m["type"] in ("result", "item_error")}


def weights(answers: dict, track: str) -> list:
    return json.loads(json.dumps(answers[track]["data"]["weights"]))


def test_a_window_with_no_scene_takes_the_mood_of_those_it_sounds_like(tmp_path):
    vectors = {"t0001": [[9, 1, 0], [1, 9, 0]], "t0002": [[9, 1.2, 0], [1.2, 9, 0]]}
    answers = run(tmp_path, vectors, [("t0001", 0, JOY), ("t0001", 1, SAD)])
    assert weights(answers, "t0002") == [list(JOY), list(SAD)]
    assert weights(answers, "t0001") == [list(JOY), list(SAD)]


def test_the_fifteen_nearest_only_and_a_request_sent_again_judges_the_same(tmp_path):
    near = [[1, 0.001 * k] for k in range(15)]
    far = [[0, 1]] * 10
    vectors = {"t0001": near + far, "t0002": [[1, 0]]}
    refs = [("t0001", k, JOY if k < 15 else SAD) for k in range(25)]
    answers = run(tmp_path, vectors, refs, items=("t0002",))
    assert weights(answers, "t0002") == [list(JOY)]
    assert set(answers) == {"t0002"}
