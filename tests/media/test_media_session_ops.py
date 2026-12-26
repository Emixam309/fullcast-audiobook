"""The media methods of WorkerSession against the fake worker (a plain process, no Docker)."""

import json
import sys
from pathlib import Path

import pytest

from fullcast.container import ProcessLauncher
from fullcast.events import read_events
from fullcast.gpu import GpuLock
from fullcast.session import Timings, WorkerSession
from fullcast.worker.protocol import (
    Assembled,
    AssembleItem,
    Extracted,
    ExtractItem,
    MediaProbe,
)

FAKE = Path(__file__).resolve().parent.parent / "fake_worker.py"
FAST = Timings(
    start_timeout=10,
    hang_timeout=5.0,
    load_timeout=5.0,
    heartbeat_interval=0.2,
    worker_heartbeat_timeout=5,
    tick=0.02,
    control_poll=0.02,
    release_timeout=5,
    shutdown_timeout=5,
    status_interval=0,
)


def open_session(project, tmp_path, **kwargs) -> WorkerSession:
    state = tmp_path / "state"
    command = [sys.executable, str(FAKE), "--state", str(state)]
    lock = GpuLock(tmp_path / "lock" / "gpu.lock", tmp_path / "lock" / "queue", poll=0.02,
                   ticket_ttl=5.0, touch_interval=0.05)  # fmt: skip
    return WorkerSession(project, "vol01", launcher=ProcessLauncher(command, project.root),
                         lock=lock, timings=FAST, **kwargs)  # fmt: skip


def requests(tmp_path) -> list[dict]:
    path = tmp_path / "state" / "requests.jsonl"
    return [json.loads(line) for line in path.read_text().splitlines()]


@pytest.fixture
def media_items(tmp_path):
    folder = tmp_path / "media_items"
    folder.mkdir()
    for code in ("e01", "e02"):
        (folder / f"{code}.mkv").write_text(json.dumps({"media_item": code}), encoding="utf-8")
    return folder


def test_the_three_media_methods_give_typed_results_and_never_take_the_gpu(
    project, tmp_path, media_items
):
    e01, e02 = media_items / "e01.mkv", media_items / "e02.mkv"
    slices = ("build/media/s0.flac", "build/media/s1.flac")
    for name in slices:
        (project.root / name).parent.mkdir(parents=True, exist_ok=True)
        (project.root / name).write_bytes(b"x")
    with open_session(project, tmp_path, outside=[media_items]) as session:
        probed = list(session.media_probe([e01, media_items / "gone.mkv"]))
        extracted = {r.item: r for r in session.media_extract([
            ExtractItem("mix", str(e02), 1, "audio", "build/media/mix.flac"),
            ExtractItem("subs", str(e02), 2, "subtitle", "build/private/media/2.ass"),
            ExtractItem("gone", str(media_items / "gone.mkv"), 1, "audio", "build/media/g.flac"),
        ])}  # fmt: skip
        (assembled,) = session.media_assemble(
            [AssembleItem("e01", slices, (0.0, 290.0), "build/media/voice.flac", mono=True)]
        )
        assert not session.lock.held
    by_ok = {r.ok: r for r in probed}
    assert isinstance(by_ok[True].data, MediaProbe) and by_ok[True].source == e01
    assert by_ok[False].error_code == "missing_file"
    assert isinstance(extracted["mix"].data, Extracted) and extracted["mix"].data.rate == 48000
    assert extracted["subs"].data == Extracted("build/private/media/2.ass", 0.0, 0, 0)
    assert extracted["gone"].error_code == "missing_file"
    assert isinstance(assembled.data, Assembled) and assembled.data.channels == 1
    assert (project.root / "build/media/voice.flac").is_file()
    sent = {r["op"]: r["params"] for r in requests(tmp_path)}
    assert list(sent) == ["media_probe", "media_extract", "media_assemble"]
    assert sent["media_probe"]["files"][0].endswith("/e01.mkv")
    assert [i["output"] for i in sent["media_extract"]["items"]] == [
        "build/media/mix.flac",
        "build/private/media/2.ass",
    ]
    assert sent["media_assemble"]["items"][0]["slices"] == list(slices)
    kinds = {e["kind"] for e in read_events(project)}
    assert not {"gpu_wait", "gpu_acquired"} & kinds


def test_an_output_outside_the_project_is_refused_before_any_request(
    project, tmp_path, media_items
):
    from fullcast.session import SessionMisuse

    item = ExtractItem("mix", str(media_items / "e01.mkv"), 1, "audio", str(tmp_path / "x.flac"))
    with open_session(project, tmp_path, outside=[media_items]) as session:
        with pytest.raises(SessionMisuse):
            list(session.media_extract([item]))
    assert not (tmp_path / "state" / "requests.jsonl").exists()
