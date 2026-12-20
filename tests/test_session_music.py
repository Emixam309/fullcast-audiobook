"""``WorkerSession.music_render`` against the fake worker: a round trip, without the GPU."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from fullcast.container import ProcessLauncher
from fullcast.events import read_events
from fullcast.music import placing
from fullcast.music.jobs import chapter_job
from fullcast.session import SessionMisuse, WorkerSession
from fullcast.worker.protocol import MusicRendered, MusicRenderItem
from music_builder import cue, plan_data, write_plan, write_settings, write_tracks, write_voice
from session_builder import FAKE_WORKER, FAST, gpu_lock

TAKES = [(0, 96000, ["0001"]), (115200, 288000, ["0002", "0003"])]  # at 24 kHz
OUTPUT = "build/chapters/vol01/07.mix.flac.part"


class Fake:
    def __init__(self, project, tmp_path: Path) -> None:
        self.project = project
        self.state = tmp_path / "state"
        self.lock_dir = tmp_path / "lock"

    def session(self) -> WorkerSession:
        command = [sys.executable, str(FAKE_WORKER), "--state", str(self.state), "--scenario", ""]
        return WorkerSession(self.project, "vol01", launcher=ProcessLauncher(
            command, self.project.root), lock=gpu_lock(self.lock_dir), timings=FAST)  # fmt: skip

    def requests(self) -> list[dict]:
        path = self.state / "requests.jsonl"
        return [json.loads(x) for x in path.read_text().splitlines()] if path.exists() else []


@pytest.fixture
def fake(project, tmp_path) -> Fake:
    return Fake(project, tmp_path)


def a_job(project) -> dict:
    write_settings(project)
    write_tracks(project, ("t0001", 4.0, 192000))
    write_plan(project, plan_data(cue("mill", segment="0002")))
    write_voice(project, TAKES)
    return chapter_job(project, "vol01", "07")


def test_music_render_makes_the_round_trip_without_the_gpu(fake, project):
    job = a_job(project)
    seen = []
    with fake.session() as session:
        for result in session.music_render([MusicRenderItem("07", json.dumps(job), OUTPUT)]):
            seen.append((result, session.lock.held))
    ((result, held),) = seen
    assert result.ok and not held
    rendered = result.data
    assert isinstance(rendered, MusicRendered)
    voice = placing.voice_from_job(job["voice"])
    placement = placing.place(voice, placing.chains(job, voice), placing.limits(job["placing"]))
    assert (rendered.output, rendered.samples) == (OUTPUT, placement.length)
    assert (rendered.voice_offset, rendered.tail) == (placement.voice_offset, placement.tail)
    assert [c.id for c in rendered.cues] == ["mill"]
    assert rendered.cues[0].start_sample == placement.chains[0].start
    assert (project.root / OUTPUT).is_file()
    (request,) = fake.requests()
    assert request["op"] == "music_render"
    assert request["params"]["items"][0]["output"] == OUTPUT
    assert json.loads(request["params"]["items"][0]["job"]) == job
    assert not {"gpu_acquired", "gpu_wait"} & {e["kind"] for e in read_events(project)}


def test_an_absolute_output_inside_the_project_is_sent_relative(fake, project):
    job = a_job(project)
    with fake.session() as session:
        absolute = str(project.root / OUTPUT)
        (result,) = session.music_render([MusicRenderItem("07", json.dumps(job), absolute)])
    assert result.ok
    assert fake.requests()[0]["params"]["items"][0]["output"] == OUTPUT


def test_an_output_outside_the_project_is_refused(fake, project, tmp_path):
    job = a_job(project)
    with fake.session() as session:
        with pytest.raises(SessionMisuse):
            list(session.music_render([MusicRenderItem("07", json.dumps(job),
                                                        str(tmp_path / "x.part"))]))  # fmt: skip
    assert fake.requests() == []


def test_music_fingerprint_makes_the_round_trip_and_the_fake_reports_the_same(project, tmp_path):
    from fullcast.worker.protocol import MusicFingerprinted, MusicFingerprintItem, MusicKnown

    state = tmp_path / "state"
    command = [sys.executable, str(FAKE_WORKER), "--state", str(state), "--scenario",
               "music-same=t0002+t0001"]  # fmt: skip
    session = WorkerSession(project, "vol01", launcher=ProcessLauncher(
        command, project.root), lock=gpu_lock(tmp_path / "lock"), timings=FAST)  # fmt: skip
    outside = tmp_path / "outside.flac"
    outside.write_bytes(b"")
    out = "build/music/fingerprints/{}.npy"
    items = [MusicFingerprintItem("t0002", str(outside), out.format("t0002"))]
    with session:
        (result,) = session.music_fingerprint(items, [MusicKnown("t0001", out.format("t0001"))])
        held = session.lock.held
    assert result.ok and not held
    assert isinstance(result.data, MusicFingerprinted)
    assert [(m.other, m.share) for m in result.data.matches] == [("t0001", 0.9)]
    assert (project.root / out.format("t0002")).is_file()
    (request,) = [json.loads(x) for x in (state / "requests.jsonl").read_text().splitlines()]
    assert request["op"] == "music_fingerprint"
    assert request["params"]["known"] == [{"id": "t0001", "path": out.format("t0001")}]
