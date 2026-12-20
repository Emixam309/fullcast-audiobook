"""Slices the crossfade cannot join cleanly: named by join_faults, refused by media_assemble."""

import io
import json

import numpy as np
import pytest

from fullcast.worker.main import Channel, RequestContext, Worker
from fullcast.worker.media_files import media_assemble
from fullcast.worker.media_math import join_faults
from fullcast.worker.protocol import AssembleItem, MediaAssembleParams

RATE = 1000


def test_two_slices_exactly_end_to_end_do_not_overlap():
    assert join_faults([1000, 1000], [0.0, 1.0], RATE) == [(1, "no_overlap")]


def test_two_slices_with_a_gap_do_not_overlap():
    assert join_faults([1000, 1000], [0.0, 1.5], RATE) == [(1, "no_overlap")]


def test_a_slice_inside_the_one_before_is_contained():
    assert join_faults([3000, 1000], [0.0, 1.0], RATE) == [(1, "contained")]
    assert join_faults([3000, 2000], [0.0, 1.0], RATE) == [(1, "contained")]  # ends with it


def test_an_empty_slice_is_named():
    assert join_faults([1000, 0], [0.0, 0.5], RATE) == [(1, "empty")]
    assert join_faults([0], [0.0], RATE) == [(0, "empty")]


def test_slices_that_overlap_even_by_one_frame_have_no_fault():
    assert join_faults([1000, 1000, 1000], [0.0, 0.999, 1.998], RATE) == []
    assert join_faults([1000], [12.0], RATE) == []


# -- media_assemble refuses them ------------------------------------------------------------------

SECRET = "zz-hidden-title"


class Sink(io.BytesIO):
    def messages(self) -> list[dict]:
        return [json.loads(line) for line in self.getvalue().splitlines()]


def ramp(seconds: float) -> np.ndarray:
    return np.linspace(-0.5, 0.5, round(seconds * RATE)).astype(np.float32)


CASES = {
    "no_overlap": ((ramp(1.0), ramp(1.0)), (0.0, 1.0)),
    "contained": ((ramp(3.0), ramp(1.0)), (0.0, 1.0)),
    "empty": ((ramp(1.0), ramp(0.0)), (0.0, 0.5)),
}


@pytest.mark.parametrize("fault", sorted(CASES))
def test_assemble_fails_the_item_writes_nothing_and_assembles_the_other(tmp_path, fault):
    pieces, starts = CASES[fault]
    arrays = {f"{SECRET}-{n}.flac": piece for n, piece in enumerate(pieces)}
    arrays["good-0.flac"], arrays["good-1.flac"] = ramp(2.0), ramp(2.0)
    for name in arrays:
        (tmp_path / name).write_bytes(b"x")
    written = {}

    def read(path):
        return arrays[path.name], RATE

    def write(path, array, rate):
        path.write_bytes(b"fLaC")
        written[path.name] = array

    bad = AssembleItem("bad", tuple(arrays)[:2], starts, f"build/{SECRET}.flac")
    good = AssembleItem("good", ("good-0.flac", "good-1.flac"), (0.0, 1.0), "build/good.flac")
    sink = Sink()
    ctx = RequestContext(Worker(Channel(io.BytesIO(), sink), {}, root=tmp_path), "r1")
    media_assemble(ctx, MediaAssembleParams((bad, good)), read=read, write=write)
    messages = sink.messages()
    (error,) = [m for m in messages if m["type"] == "item_error"]
    assert error["item"] == "bad" and error["code"] == "failed"
    assert fault in error["message"] and "1" in error["message"]
    assert SECRET not in error["message"] and ".flac" not in error["message"]
    assert not (tmp_path / "build" / f"{SECRET}.flac").exists()
    assert list(written) == ["good.flac.part"]
    (result,) = [m for m in messages if m["type"] == "result"]
    assert result["item"] == "good" and (tmp_path / "build/good.flac").is_file()
