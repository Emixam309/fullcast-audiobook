"""From the sound heard to the mix: the host's chapter job, rendered by the real worker.

A loop proposed, its listening sound made by the real ``music_splice``, kept by the owner's
answer filed by ``asking.record``; a plan takes it, ``jobs.chapter_job`` makes the job, and the
real ``music_render`` renders it (numpy on the host; files through a fake adapter): the music
around the splice is, sample for sample, the sound heard. A decoding changed since is refused,
by the transition's id."""

from __future__ import annotations

import io
import json
from pathlib import Path

import numpy as np
from music_signals import noise, pcm

from fullcast.music import paths, placing
from fullcast.music.asking import record
from fullcast.music.jobs import chapter_job
from fullcast.music.proofs import splice_spec
from fullcast.music.registry import load_registry
from fullcast.review.requests import RequestStore
from fullcast.worker import music_render, music_splice
from fullcast.worker.main import Channel, RequestContext, Worker
from fullcast.worker.music_files import pcm_sha256
from fullcast.worker.music_geometry import music_track, to_pcm16
from fullcast.worker.protocol import (
    MusicRendered,
    MusicRenderItem,
    MusicRenderParams,
    MusicSpliced,
    MusicSpliceItem,
    MusicSpliceParams,
    from_dict,
)
from music_builder import (
    EVEN,
    EVEN_IDS,
    LONG_AGO,
    S,
    cue,
    plan_data,
    submitted,
    write_annotation,
    write_decoded,
    write_plan,
    write_registry,
    write_settings,
    write_tracks,
    write_voice,
)

LOOP = {"id": "x00001", "kind": "loop", "track": "t0001", "from": 20 * S, "to": 10 * S,
        "fade": {"samples": 481, "shape": "sqrt"}, "origin": "manual", "state": "proposed",
        "proposed_at": LONG_AGO}  # fmt: skip
DECODED = pcm(noise(30.0, 0.1, seed=31, channels=2))
OUTPUT = "build/chapters/vol01/07.mix.flac.part"


class FilesAsArrays:
    """The worker's file adapter: what is read and written, as arrays, by project path."""

    def __init__(self, root: Path, arrays: dict[str, np.ndarray]) -> None:
        self.root, self.arrays, self.written = root, arrays, {}

    def _name(self, path: Path) -> str:
        return path.resolve().relative_to(self.root.resolve()).as_posix()

    def read_pcm16(self, path: Path) -> np.ndarray:
        return self.arrays[self._name(path)]

    def read_voice(self, path: Path):
        voice = np.zeros(EVEN[-1][1], dtype=np.float32)
        for start, end, _ in EVEN:
            voice[start:end] = noise((end - start) / S, 0.05, seed=start + 1)
        return voice, S

    def resample(self, samples, rate, to_rate):  # pragma: no cover - the voice is at 48 kHz
        raise AssertionError("no resampling here")

    def write_flac16(self, path: Path, samples: np.ndarray, rate: int) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"fLaC")
        self.written[self._name(path)] = np.array(samples)


def run(op, root: Path, params, files: FilesAsArrays) -> dict:
    sink = io.BytesIO()
    ctx = RequestContext(Worker(Channel(io.BytesIO(), sink), {}, root=root), "r1")
    op(ctx, params, io=files)
    (got,) = [m for m in map(json.loads, sink.getvalue().splitlines())
              if m["type"] in ("result", "item_error")]  # fmt: skip
    assert got["type"] == "result", json.dumps(got)
    return got["data"]


def decoded_as(project, samples: np.ndarray) -> None:
    """The catalogue's decoding of t0001 is ``samples`` (its digest as the worker counts it)."""
    data = json.loads(paths.library_path(project).read_text(encoding="utf-8"))
    data["tracks"][0]["decoded"]["pcm_sha256"] = pcm_sha256(samples)
    paths.library_path(project).write_text(json.dumps(data), encoding="utf-8")


def heard_and_kept(project, files: FilesAsArrays) -> dict:
    """The loop's listening sound made by the worker, the request answered ``keep`` and filed:
    the register's ``listen`` is what ``fullcast music ask`` writes."""
    write_registry(project, LOOP)
    entry = load_registry(project).get("x00001")
    listen = paths.relative(project, paths.listen_dir(project) / "x00001.flac")
    item = MusicSpliceItem("x00001", splice_spec(project, entry, "listen"), listen)
    made = from_dict(MusicSpliced, run(music_splice.music_splice, project.root,
                                       MusicSpliceParams((item,)), files))  # fmt: skip
    sound = files.written[listen]
    request = submitted(project, "x00001")  # copies a sound file under the request
    media = RequestStore(project).load(request).items[0].variants[0].file
    media_path = f"review/requests/{request}/media/{media}"
    files.arrays[media_path] = sound
    spec = json.loads(item.spec)
    heard = {"media": media_path, "pcm_sha256": made.pcm_sha256, "form": spec["form"],
             "splices": list(made.splices), "before_s": spec["before_s"],
             "after_s": spec["after_s"], "geometry": placing.GEOMETRY,
             "pcm": {t: v["pcm_sha256"] for t, v in spec["tracks"].items()}}  # fmt: skip
    write_registry(project, {**LOOP, "listen": heard})
    record(project, out=lambda line: None)
    kept = load_registry(project).get("x00001")
    assert kept.state == "kept" and kept.listen == heard
    return {"sound": sound, "splice": made.splices[0]}


def setup(project) -> FilesAsArrays:
    write_settings(project)
    write_tracks(project, ("t0001", 30.0, len(DECODED)))
    write_decoded(project, "t0001")
    decoded_as(project, DECODED)
    write_annotation(project, EVEN_IDS)
    write_voice(project, EVEN, rate=S)
    write_plan(project, plan_data(cue(path=["x00001"])))
    return FilesAsArrays(project.root, {"build/music/decoded/t0001.flac": DECODED})


def render(project, files: FilesAsArrays) -> tuple[dict, MusicRendered]:
    job = chapter_job(project, "vol01", "07")
    item = MusicRenderItem("07", json.dumps(job), OUTPUT)
    data = run(music_render.music_render, project.root, MusicRenderParams((item,)), files)
    return job, from_dict(MusicRendered, data)


def test_the_hosts_job_renders_in_the_worker_as_heard(project):
    files = setup(project)
    heard = heard_and_kept(project, files)
    job, rendered = render(project, files)
    assert rendered.refused == () and OUTPUT in files.written
    assert rendered.cues[0].path == ("x00001",)
    # the chain's music track before any gain: around the splice, the sound heard itself
    (chain,) = placing.chains(job, placing.voice_from_job(job["voice"]))
    track = to_pcm16(music_track({"t0001": DECODED}, chain.legs))
    start = 20 * S - heard["splice"]  # the splice is 20 s into the route
    assert np.array_equal(track[start : start + len(heard["sound"])], heard["sound"])


def test_a_decoding_changed_since_the_sound_was_heard_is_refused_by_its_id(project):
    files = setup(project)
    heard_and_kept(project, files)
    changed = DECODED.copy()
    changed[20 * S - 10, 0] = 30000  # one sample, just before the splice
    files.arrays["build/music/decoded/t0001.flac"] = changed
    decoded_as(project, changed)
    job, rendered = render(project, files)
    assert job["proofs"]["x00001"]["decode_changed"] is True
    assert rendered.refused == ("x00001",)
    assert OUTPUT in files.written  # played as it is, and named
