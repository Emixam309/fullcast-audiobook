"""Joining slices with crossfades, and their levels (pure numpy, run as they are)."""

import io
import json

import numpy as np
import pytest

from fullcast.worker.main import Channel, RequestContext, Worker
from fullcast.worker.media_files import media_assemble
from fullcast.worker.media_math import crossfade_join, frame_levels
from fullcast.worker.protocol import (
    SLICE_LEVEL_FRAME,
    Assembled,
    AssembleItem,
    MediaAssembleParams,
    from_dict,
)

RATE = 8000


def tone(start: float, seconds: float, channels: int = 0) -> np.ndarray:
    """A 220 Hz tone from ``start`` seconds of one clock, ``seconds`` long."""
    t = start + np.arange(int(round(seconds * RATE))) / RATE
    wave = 0.5 * np.sin(2 * np.pi * 220.0 * t)
    return (
        wave if not channels else np.stack([wave * (c + 1) / channels for c in range(channels)], 1)
    )


def test_two_slices_overlapping_one_second_join_without_a_jump():
    first, second = tone(0.0, 4.0), tone(3.0, 4.0)
    joined = crossfade_join([first, second], [0.0, 3.0], RATE)
    assert len(joined) == 7 * RATE
    assert np.max(np.abs(joined - tone(0.0, 7.0))) < 1e-3
    assert np.max(np.abs(np.diff(joined))) <= np.max(np.abs(np.diff(tone(0.0, 7.0)))) + 1e-3


def test_the_crossfade_goes_linearly_from_one_slice_to_the_other():
    joined = crossfade_join([np.ones(3 * RATE), np.zeros(3 * RATE)], [0.0, 2.0], RATE)
    fade = joined[2 * RATE : 3 * RATE]
    assert np.all(np.diff(fade) < 0) and fade[0] > 0.99 and fade[-1] < 0.01
    assert np.all(joined[: 2 * RATE] == 1.0) and np.all(joined[3 * RATE :] == 0.0)


def test_a_single_slice_is_given_back_as_it_is():
    piece = tone(0.0, 1.5, channels=2)
    assert np.array_equal(crossfade_join([piece], [12.0], RATE), piece)


def test_stereo_slices_keep_their_channels_and_a_gap_is_silence():
    joined = crossfade_join([tone(0.0, 1.0, 2), tone(2.0, 1.0, 2)], [0.0, 2.0], RATE)
    assert joined.shape == (3 * RATE, 2)
    assert np.all(joined[RATE : 2 * RATE] == 0.0)


def test_slices_out_of_order_or_unlike_are_refused():
    with pytest.raises(ValueError):
        crossfade_join([tone(0.0, 1.0), tone(0.0, 1.0)], [1.0, 0.0], RATE)
    with pytest.raises(ValueError):
        crossfade_join([tone(0.0, 1.0), tone(0.0, 1.0, 2)], [0.0, 0.5], RATE)
    with pytest.raises(ValueError):
        crossfade_join([], [], RATE)


def test_the_levels_of_digital_silence_are_the_floor():
    levels = frame_levels(np.zeros(RATE), RATE, 0.1)
    assert len(levels) == 10 and np.all(levels == -100.0)


def test_the_levels_of_a_full_scale_square_are_zero_db_and_a_partial_frame_counts():
    levels = frame_levels(np.ones(RATE + RATE // 20), RATE, 0.1)
    assert len(levels) == 11 and np.allclose(levels, 0.0)
    stereo = np.stack([np.ones(RATE), np.zeros(RATE)], 1)
    assert np.allclose(frame_levels(stereo, RATE, 0.1), 20 * np.log10(0.5))


# -- the media_assemble op, with a fake reader and writer -----------------------------------


class Sink(io.BytesIO):
    def messages(self) -> list[dict]:
        return [json.loads(line) for line in self.getvalue().splitlines()]


class Store:
    """Arrays by file name: ``read`` gives them, ``write`` keeps what was written."""

    def __init__(self, root, arrays):
        self.root, self.arrays, self.written = root, arrays, {}
        for name in arrays:
            (root / name).parent.mkdir(parents=True, exist_ok=True)
            (root / name).write_bytes(b"x")

    def read(self, path):
        return self.arrays[path.relative_to(self.root).as_posix()], RATE

    def write(self, path, array, rate):
        path.write_bytes(b"fLaC")
        self.written[path.name] = (np.array(array), rate)


def run_assemble(tmp_path, arrays, item):
    sink = Sink()
    ctx = RequestContext(Worker(Channel(io.BytesIO(), sink), {}, root=tmp_path), "r1")
    store = Store(tmp_path, arrays)
    media_assemble(ctx, MediaAssembleParams((item,)), read=store.read, write=store.write)
    return sink.messages(), store


def test_assemble_averages_the_channels_when_mono_is_asked(tmp_path):
    arrays = {"a.flac": tone(0.0, 2.0, 2), "b.flac": tone(1.0, 2.0, 2)}
    item = AssembleItem("ep", ("a.flac", "b.flac"), (0.0, 1.0), "build/voice.flac", mono=True)
    messages, store = run_assemble(tmp_path, arrays, item)
    (result,) = [m for m in messages if m["type"] == "result"]
    data = from_dict(Assembled, result["data"])
    assert (data.seconds, data.rate, data.channels) == (3.0, RATE, 1)
    assert data.frame == SLICE_LEVEL_FRAME and len(data.levels) == 30
    written, rate = store.written["voice.flac.part"]
    assert rate == RATE and written.ndim == 1
    expected = crossfade_join([arrays["a.flac"], arrays["b.flac"]], [0.0, 1.0], RATE).mean(1)
    assert np.allclose(written, expected)
    assert (tmp_path / "build/voice.flac").read_bytes() == b"fLaC"
    assert not (tmp_path / "build/voice.flac.part").exists()


def test_assemble_keeps_the_channels_without_mono(tmp_path):
    arrays = {"a.flac": tone(0.0, 1.0, 2)}
    item = AssembleItem("ep", ("a.flac",), (0.0,), "build/rest.flac")
    messages, store = run_assemble(tmp_path, arrays, item)
    (result,) = [m for m in messages if m["type"] == "result"]
    assert result["data"]["channels"] == 2
    assert np.array_equal(store.written["rest.flac.part"][0], arrays["a.flac"].astype(np.float32))


@pytest.mark.parametrize(
    ("item", "code"),
    [
        (AssembleItem("ep", ("a.flac", "gone.flac"), (0.0, 1.0), "build/x.flac"), "missing_file"),
        (AssembleItem("ep", ("a.flac",), (0.0, 1.0), "build/x.flac"), "bad_request"),
        (AssembleItem("ep", (), (), "build/x.flac"), "bad_request"),
        (AssembleItem("ep", ("a.flac",), (0.0,), "../outside.flac"), "bad_request"),
    ],
)
def test_assemble_fails_one_item_on_bad_input(tmp_path, item, code):
    messages, store = run_assemble(tmp_path, {"a.flac": tone(0.0, 1.0)}, item)
    (error,) = [m for m in messages if m["type"] == "item_error"]
    assert error["item"] == "ep" and error["code"] == code
    assert store.written == {}
