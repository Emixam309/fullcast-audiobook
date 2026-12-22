"""Instruments heard and nearest tracks: the pass, the neighbours, the display (fake worker)."""

# ruff: noqa: F811 - the fixture ``work`` is imported, then asked for by its name
from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

from test_analyze_command import work  # noqa: F401 - two invented tracks, t0001 and t0002
from test_hints import analyze, use
from test_show_command import S

from fullcast import cli
from fullcast.music import instruments, paths
from fullcast.music.hints import hints_path, load_hints, measure
from fullcast.music.library import load_library
from music_builder import FakeSessions, write_settings, write_tracks

ROOT = Path(__file__).resolve().parents[2]
PCM = "d" * 64


def put(path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data), "utf-8")


def library(project, count: int = 8) -> None:
    write_settings(project)
    write_tracks(project, *[(f"t{n:04}", 10.0, 10 * S) for n in range(1, count + 1)])


def planted(project, track, vector, *, pcm=PCM, revision=instruments.REVISION, heard=()) -> None:
    put(instruments.prints_path(project, track), {
        "format": 1, "track": track, "pcm_sha256": pcm,
        "model": {"name": "instruments", "revision": revision},
        "instruments": [list(x) for x in heard], "print": vector, "starts": [0.0],
    })  # fmt: skip


# a family of close prints around t0001, one far from them
VECTORS = {
    "t0001": [10.0, 0.0, 0.0], "t0002": [10.0, 0.1, 0.0], "t0003": [10.0, 0.4, 0.0],
    "t0004": [10.0, 0.9, 0.0], "t0005": [10.0, 1.6, 0.0], "t0006": [10.0, 2.5, 0.0],
    "t0007": [10.0, 3.6, 0.0], "t0008": [0.0, 0.0, 10.0],
}  # fmt: skip


def plant(project, vectors=VECTORS) -> None:
    library(project)
    for track, vector in vectors.items():
        planted(project, track, vector)


def near(project, track="t0001") -> list[str]:
    return [n["track"] for n in instruments.neighbours(project, track)]


def test_the_revision_is_the_registry_s():
    spec = importlib.util.spec_from_file_location("pins_instr", ROOT / "docker/pinned_models.py")
    pins = importlib.util.module_from_spec(spec)
    sys.modules["pins_instr"] = pins
    spec.loader.exec_module(pins)
    assert pins.MODELS[instruments.MODEL].revision == instruments.REVISION


def test_five_neighbours_closest_first_computed_when_read(project):
    plant(project)
    found = instruments.neighbours(project, "t0001")
    assert [n["track"] for n in found][0] == "t0002" and len(found) == 5
    assert "t0008" not in near(project) and "t0001" not in near(project)
    cosines = [n["cosine"] for n in found]
    assert cosines == sorted(cosines, reverse=True) and cosines[0] <= 1.0


def test_under_three_prints_none_and_only_this_decoding_and_model_count(project):
    library(project)
    planted(project, "t0001", [1.0, 0.0])
    planted(project, "t0002", [1.0, 0.1])
    assert near(project) == []
    planted(project, "t0003", [0.0, 1.0], pcm="e" * 64)
    planted(project, "t0004", [0.0, 1.0], revision="0" * 40)
    assert near(project) == []
    planted(project, "t0005", [0.0, 1.0])
    assert near(project) == ["t0002", "t0005"]
    assert near(project, "t0003") == []


def test_the_group_and_a_refused_pair_are_left_out(project):
    plant(project)
    path = paths.library_path(project)
    data = json.loads(path.read_text("utf-8"))
    data["tracks"][1]["same_as"] = "t0001"
    path.write_text(json.dumps(data), "utf-8")
    put(paths.sheet_path(project, "t0001"), {"format": 1, "distinct_from": ["t0003"]})
    put(paths.sheet_path(project, "t0004"), {"format": 1, "distinct_from": ["t0001"]})
    assert near(project)[:2] == ["t0005", "t0006"]
    assert not {"t0002", "t0003", "t0004"} & set(near(project))


def test_the_pass_measures_then_the_hints_hold_the_instruments(work, tmp_path, monkeypatch, capsys):
    fake = use(monkeypatch, tmp_path, "music-seconds=10")
    before = {p: p.read_bytes() for p in paths.music_dir(work).rglob("*") if p.is_file()}
    code, said = analyze(work, capsys, "--all", "--instruments")
    assert code == 0, said
    assert "instruments: 2 track(s) measured, 0 up to date or not measured" in said
    assert [r["op"] for r in fake.requests()] == ["music_decode", "music_instruments",
                                                 "music_hints"]  # fmt: skip
    (item,) = [i for i in fake.requests("music_instruments")[0]["params"]["items"]
               if i["id"] == "t0001"]  # fmt: skip
    assert item["output"] == "build/music/prints/t0001.json"
    assert item["prints"] == "build/music/prints/t0001.npy"
    heard = [["Piano", 0.41], ["Violin, fiddle", 0.22]]
    assert load_hints(work, "t0001")["instruments"] == heard
    after = {p: p.read_bytes() for p in paths.music_dir(work).rglob("*") if p.is_file()}
    changed = {p.name for p, data in after.items() if before.get(p) != data}
    assert changed <= {".lock", "library.json"}
    assert not list(paths.music_dir(work).glob("sheets/*"))


def test_a_second_run_opens_no_session_a_new_track_or_revision_measures(
    work, tmp_path, monkeypatch, capsys
):
    use(monkeypatch, tmp_path / "first")
    analyze(work, capsys, "t0001", "--instruments")
    second = use(monkeypatch, tmp_path / "second")
    code, said = analyze(work, capsys, "t0001", "--instruments")
    assert code == 0 and second.opened == 0
    assert "instruments: 0 track(s) measured, 1 up to date or not measured" in said
    third = use(monkeypatch, tmp_path / "third")
    analyze(work, capsys, "--all", "--instruments")
    (request,) = third.requests("music_instruments")
    assert [i["id"] for i in request["params"]["items"]] == ["t0002"]
    path = instruments.prints_path(work, "t0001")
    data = json.loads(path.read_text("utf-8"))
    put(path, {**data, "model": {"name": "instruments", "revision": "0" * 40}})
    fourth = use(monkeypatch, tmp_path / "fourth")
    analyze(work, capsys, "--all", "--instruments")
    (request,) = fourth.requests("music_instruments")
    assert [i["id"] for i in request["params"]["items"]] == ["t0001"]


def test_an_old_hints_file_reads_as_null_and_is_completed_without_measuring(
    work, tmp_path, monkeypatch, capsys
):
    use(monkeypatch, tmp_path / "first")
    analyze(work, capsys, "t0001", "--no-gpu")
    old = load_hints(work, "t0001")
    assert old.pop("instruments") is None
    put(hints_path(work, "t0001"), old)
    fake = FakeSessions(tmp_path / "second")
    measure(work, fake, ["t0001"], out=lambda line: None)
    assert fake.opened == 0
    assert load_hints(work, "t0001") == {**old, "instruments": None}


def test_both_passes_run_then_the_hints(work, tmp_path, monkeypatch, capsys):
    fake = use(monkeypatch, tmp_path, "music-seconds=10")
    code, said = analyze(work, capsys, "t0001", "--vocals", "--instruments")
    assert code == 0, said
    ops = [r["op"] for r in fake.requests()]
    assert ops.index("music_vocals") < ops.index("music_instruments") < ops.index("music_hints")
    assert "music_analyze" not in ops


def test_without_the_gpu_it_is_refused_in_one_line(work, tmp_path, monkeypatch, capsys):
    fake = use(monkeypatch, tmp_path)
    code, said = analyze(work, capsys, "t0001", "--instruments", "--no-gpu")
    assert code == 1 and fake.opened == 0
    assert len(said.strip().splitlines()) == 1 and "--instruments needs the GPU" in said


def test_an_image_without_the_model_gives_its_line_and_exit_1(work, tmp_path, monkeypatch, capsys):
    use(monkeypatch, tmp_path, "music-seconds=10,no-instruments")
    code, said = analyze(work, capsys, "t0001", "--instruments")
    assert code == 1 and "rebuild the image" in said
    assert not instruments.prints_path(work, "t0001").exists()
    assert load_hints(work, "t0001")["instruments"] is None


def test_a_track_that_cannot_be_measured_is_said(work, tmp_path, monkeypatch, capsys):
    use(monkeypatch, tmp_path / "first", "music-seconds=10")
    analyze(work, capsys, "t0001", "--no-gpu")  # decoded before the failure is planted
    use(monkeypatch, tmp_path / "second", "music-seconds=10,item-error=t0001")
    code, said = analyze(work, capsys, "t0001", "--instruments")
    assert "t0001: instruments not measured (failed)" in said
    assert "instruments: 0 track(s) measured" in said


def show(project, capsys, track="t0001") -> str:
    code = cli.main(["music", "show", track, "--project", str(project.root)])
    said = capsys.readouterr().out
    assert code == 0, said
    return said.split("computed hints, to be heard:")[1].split("transitions (")[0]


def test_show_gives_instruments_and_close_tracks_past_the_boundary_too(project, capsys):
    plant(project)
    planted(project, "t0001", VECTORS["t0001"], heard=[("Piano", 0.41), ("Violin, fiddle", 0.22)])
    said = show(project, capsys)
    assert "instruments: Piano 41%; Violin, fiddle 22%" in said
    assert "sounds close to: t0002 (" in said
    assert "Mill on the Hill" not in said and load_library(project).get("t0001").id == "t0001"


def test_show_measured_with_nothing_heard_and_never_measured(project, capsys):
    library(project, 2)
    said = show(project, capsys)
    assert "fullcast music analyze t0001 --instruments" in said
    assert "instruments:" not in said and "sounds close to" not in said
    planted(project, "t0001", None)
    said = show(project, capsys)
    assert "instruments: none heard" in said and "sounds close to: none" in said
