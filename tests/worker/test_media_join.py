"""The media_join op: the parts of a composite reference end to end with their gaps."""

import io
import json
import sys
from pathlib import Path

import numpy as np
import pytest

from fullcast.container import ProcessLauncher
from fullcast.events import read_events
from fullcast.gpu import GpuLock
from fullcast.session import Timings, WorkerSession
from fullcast.worker import audio_cut
from fullcast.worker.main import Channel, RequestContext, Worker
from fullcast.worker.media_files import media_join
from fullcast.worker.media_math import join_with_gaps
from fullcast.worker.protocol import (
    LEVEL_FRAME,
    OPS,
    CutAudio,
    JoinItem,
    JoinPart,
    MediaJoinParams,
    from_dict,
)

RATE = 16000


def tone(seconds: float, channels: int = 0) -> np.ndarray:
    wave = 0.3 * np.sin(2 * np.pi * 220.0 * np.arange(int(seconds * RATE)) / RATE)
    return wave if not channels else np.stack([wave] * channels, 1)


def test_the_pieces_are_joined_with_digital_silence_between_them():
    joined = join_with_gaps([tone(1.0), tone(0.5), tone(0.25)], [0.35, 0.12, 0.0], RATE)
    assert len(joined) == int(1.75 * RATE) + int(0.35 * RATE) + int(0.12 * RATE)
    first_gap = joined[RATE : RATE + int(0.35 * RATE)]
    second = RATE + int(0.35 * RATE) + RATE // 2
    assert not first_gap.any() and not joined[second : second + int(0.12 * RATE)].any()


# -- the op, with a fake reader -------------------------------------------------------------


class Sink(io.BytesIO):
    def messages(self) -> list[dict]:
        return [json.loads(line) for line in self.getvalue().splitlines()]


@pytest.fixture(autouse=True)
def even(monkeypatch):
    # the engine's loudness needs a library of the image: the levels are measured as they are
    monkeypatch.setattr(audio_cut, "_evened", lambda samples, rate: samples)


def run_join(root, arrays, item, rates=None):
    for name in arrays:
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_bytes(b"x")

    def read(path):
        name = path.relative_to(root).as_posix()
        return arrays[name], (rates or {}).get(name, RATE)

    sink = Sink()
    ctx = RequestContext(Worker(Channel(io.BytesIO(), sink), {}, root=root), "r1")
    media_join(ctx, MediaJoinParams((item,)), read=read)
    return sink.messages()


def test_three_parts_make_one_reference_of_the_length_and_format_wanted(tmp_path):
    arrays = {"p1.wav": tone(1.0), "p2.wav": tone(0.5, channels=2), "p3.wav": tone(0.25)}
    item = JoinItem("Ilse/calm", (JoinPart("p1.wav", 0.35), JoinPart("p2.wav", 0.12),
                                  JoinPart("p3.wav")), "voices/ilse/calm.wav")  # fmt: skip
    messages = run_join(tmp_path, arrays, item)
    (result,) = [m for m in messages if m["type"] == "result"]
    data = from_dict(CutAudio, result["data"])
    assert data.seconds == pytest.approx(1.75 + 0.35 + 0.12, abs=1e-3)
    assert (data.rate, data.channels, data.frame) == (RATE, 2, LEVEL_FRAME)
    assert len(data.levels) == round(data.seconds / LEVEL_FRAME)
    assert min(data.levels) < -90 < max(data.levels)  # the gaps are digital silence
    written = (tmp_path / "voices/ilse/calm.wav").read_bytes()
    assert written[:4] == b"RIFF" and written[8:12] == b"WAVE"  # a reference as cut_audio writes
    at = written.index(b"data") + 4
    size = int.from_bytes(written[at : at + 4], "little")
    assert size == round(data.seconds * RATE) * 4 == len(written) - at - 4  # mono float32
    assert sorted(p.name for p in tmp_path.rglob("*.part")) == []


def test_parts_of_unlike_rates_fail_their_item_and_write_nothing(tmp_path):
    arrays = {"p1.wav": tone(1.0), "p2.wav": tone(1.0)}
    item = JoinItem("x", (JoinPart("p1.wav", 0.35), JoinPart("p2.wav")), "out/x.wav")
    messages = run_join(tmp_path, arrays, item, rates={"p2.wav": 24000})
    (error,) = [m for m in messages if m["type"] == "item_error"]
    assert error["item"] == "x" and error["code"] == "failed"
    assert not (tmp_path / "out").exists()


def test_an_output_outside_the_project_is_refused(tmp_path):
    item = JoinItem("x", (JoinPart("p1.wav"),), str(tmp_path.parent / "x.wav"))
    messages = run_join(tmp_path, {"p1.wav": tone(1.0)}, item)
    (error,) = [m for m in messages if m["type"] == "item_error"]
    assert error["code"] == "bad_request" and not (tmp_path.parent / "x.wav").exists()


def test_the_join_needs_no_gpu():
    assert not OPS["media_join"].gpu


# -- the method of WorkerSession, against the fake worker -----------------------------------

FAKE = Path(__file__).resolve().parent.parent / "fake_worker.py"
FAST = Timings(start_timeout=10, hang_timeout=5.0, load_timeout=5.0, heartbeat_interval=0.2,
               worker_heartbeat_timeout=5, tick=0.02, control_poll=0.02, release_timeout=5,
               shutdown_timeout=5, status_interval=0)  # fmt: skip


def test_the_session_gives_the_parts_by_their_paths_in_the_container(project, tmp_path):
    outside = tmp_path / "clips"
    outside.mkdir()
    (outside / "a.wav").write_bytes(b"x")
    (project.root / "build" / "b.wav").parent.mkdir(parents=True, exist_ok=True)
    (project.root / "build" / "b.wav").write_bytes(b"x")
    command = [sys.executable, str(FAKE), "--state", str(tmp_path / "state")]
    lock = GpuLock(tmp_path / "lock" / "gpu.lock", tmp_path / "lock" / "queue", poll=0.02,
                   ticket_ttl=5.0, touch_interval=0.05)  # fmt: skip
    item = JoinItem("Ilse/calm", (JoinPart(str(outside / "a.wav"), 0.35),
                                  JoinPart("build/b.wav")), "voices/ilse/calm.wav")  # fmt: skip
    with WorkerSession(project, "vol01", launcher=ProcessLauncher(command, project.root),
                       lock=lock, timings=FAST, outside=[outside]) as session:  # fmt: skip
        (joined,) = session.media_join([item])
        assert not session.lock.held
    assert isinstance(joined.data, CutAudio) and joined.data.seconds == pytest.approx(2.35)
    assert (project.root / "voices/ilse/calm.wav").is_file()
    sent = [json.loads(line) for line in (tmp_path / "state" / "requests.jsonl").read_text()
            .splitlines()]  # fmt: skip
    (request,) = [r for r in sent if r["op"] == "media_join"]
    sources = [p["source"] for p in request["params"]["items"][0]["parts"]]
    assert sources[1] == "build/b.wav"
    assert sources[0] == f"{outside.as_posix()}/a.wav"  # as the launcher shows it to the worker
    assert not {"gpu_wait", "gpu_acquired"} & {e["kind"] for e in read_events(project)}


def test_the_fake_session_joins_the_descriptions_of_the_parts(project):
    from fake_media_session import FakeMediaSession

    for name, word in (("a.json", " We"), ("b.json", " ride.")):
        sound = {"seconds": 1.0, "words": [[word, 0.2, 0.6]], "loud": [[0.2, 0.6]],
                 "voices": [[0.0, 1.0, "A"]]}  # fmt: skip
        (project.root / name).write_text(json.dumps(sound), encoding="utf-8")
    session = FakeMediaSession(project, "vol01")
    item = JoinItem("x", (JoinPart("a.json", 0.35), JoinPart("b.json")), "out.json")
    (joined,) = session.media_join([item])
    out = json.loads((project.root / "out.json").read_text(encoding="utf-8"))
    assert joined.data.seconds == out["seconds"] == 2.35
    assert out["words"] == [[" We", 0.2, 0.6], [" ride.", 1.55, 1.95]]
    assert len(joined.data.levels) == round(2.35 / LEVEL_FRAME)
