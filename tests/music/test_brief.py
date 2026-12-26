"""``fullcast.music.brief``: the chapter dossiers, the digest of the sheets and the batches."""

from __future__ import annotations

import json

from fullcast.music import paths
from fullcast.music.brief import batches, write_brief
from fullcast.music.pins import add_pin
from music_builder import (
    EVEN,
    EVEN_IDS,
    cue,
    kept,
    light,
    plan_data,
    write_annotation,
    write_plan,
    write_registry,
    write_settings,
    write_tracks,
    write_voice,
)

S = 48000


def work(project):
    """vol01 07 assembled, vol01 08 not; t0001 and t0002 the same recording, t0003 alone with a
    sheet of the same theme as t0001; t0002 laid in vol00 earlier."""
    write_settings(project)
    write_tracks(project, ("t0001", 10.0, 10 * S), ("t0002", 10.0, 10 * S),
                 ("t0003", 30.0, 30 * S))  # fmt: skip
    library = json.loads(paths.library_path(project).read_text("utf-8"))
    library["tracks"][1]["same_as"] = "t0001"
    paths.library_path(project).write_text(json.dumps(library), "utf-8")
    sheets = paths.sheet_path(project, "t0001").parent
    sheets.mkdir(parents=True)
    paths.sheet_path(project, "t0001").write_text(json.dumps(
        {"format": 1, "description": "Slow strings", "energy": 1, "same_theme_as": ["t0003"]}),
        "utf-8")  # fmt: skip
    paths.sheet_path(project, "t0003").write_text('{"format": 1, "energy": 3}', "utf-8")
    write_registry(project, kept("x00001", "loop", "t0003", bars=8))
    for chapter in ("07", "08"):
        write_annotation(project, EVEN_IDS, "vol01", chapter, text="Words said here.")
    write_voice(project, EVEN, rate=S, volume="vol01", chapter="07")
    write_annotation(project, EVEN_IDS, "vol00", "01")
    write_plan(project, plan_data(cue(track="t0002"), volume="vol00", chapter="01"), "vol00", "01")
    return project


def test_the_three_kinds_of_files_are_written_under_build_private_only(project):
    work(project)
    before = set(project.root.rglob("*"))
    report = write_brief(project, "vol01")
    folder = paths.private_dir(project, "vol01")
    made = set(project.root.rglob("*")) - before
    assert made and all(p == folder or folder in p.parents for p in made if p.is_file())
    assert report.folder == folder and report.chapters == ("07", "08") and report.tracks == 3
    assert sorted(p.name for p in folder.iterdir()) == ["07.md", "08.md", "batches.json",
                                                        "tracks.md"]  # fmt: skip
    assert json.loads((folder / "batches.json").read_text("utf-8")) == {
        "format": 1,
        "batches": [["07", "08"]],
    }


def test_the_digest_holds_no_title_nor_file_name(project):
    work(project)
    write_brief(project, "vol01")
    digest = (paths.private_dir(project, "vol01") / "tracks.md").read_text("utf-8")
    for word in ("Mill", "mill-on-the-hill", "invented-album", "D:/music"):
        assert word not in digest
    assert "## t0001" in digest and "Slow strings" in digest
    assert "same recording as: t0002" in digest
    assert "already laid: in this volume nowhere; before it vol00/01" in digest  # by group
    assert "x00001 loop" in digest and "8 bars" in digest
    assert "- t0001 and t0003" in digest
    assert "t0002" in digest.split("## Tracks without a sheet")[1]


def test_without_transitions_the_digest_gives_none_and_marks_the_ais_sheets(project):
    work(project)
    path = paths.sheet_path(project, "t0003")
    path.write_text('{"format": 1, "energy": 3, "described_by": "ai"}', "utf-8")
    register = paths.registry_path(project).read_bytes()
    write_settings(project, light())
    write_brief(project, "vol01")
    digest = (paths.private_dir(project, "vol01") / "tracks.md").read_text("utf-8")
    assert "No transitions in the plans of this work" in digest
    for word in ("x00001", "kept transitions", "Same theme", "t0001 and t0003"):
        assert word not in digest
    assert "not heard by the owner" in digest.split("## t0003")[1]
    assert "not heard" not in digest.split("## t0003")[0]
    assert "t0002" in digest.split("## Tracks without a sheet")[1]
    assert paths.registry_path(project).read_bytes() == register  # nothing kept is dropped
    write_settings(project)
    write_brief(project, "vol01")
    assert "x00001 loop" in (paths.private_dir(project, "vol01") / "tracks.md").read_text("utf-8")


def test_a_dossier_marks_estimates_pins_pauses_and_the_plan(project):
    work(project)
    add_pin(project, "vol01", "08", "0005", "t0003", note="the owner's choice")
    write_plan(project, plan_data(cue(track="t0003"), volume="vol01", chapter="07"))
    write_brief(project, "vol01")
    folder = paths.private_dir(project, "vol01")
    assembled, estimated = (
        (folder / "07.md").read_text("utf-8"),
        (folder / "08.md").read_text("utf-8"),
    )
    assert "as assembled" in assembled and "estimated" in estimated
    assert "-- pause 1.00 s --" in assembled
    assert "p001: segment 0005, track t0003 (the owner's choice)" in estimated
    assert "p001" not in assembled
    assert '"track": "t0003"' in assembled
    assert "0001 | 0:00.0 | 1.0 s | narrator | Words said here." in assembled


def test_a_segment_inside_a_take_is_marked(project):
    work(project)
    write_voice(project, [(0, S, ["0001", "0002"])] + EVEN[2:], rate=S, volume="vol01",
                chapter="07")  # fmt: skip
    write_brief(project, "vol01", ["07"])
    dossier = (paths.private_dir(project, "vol01") / "07.md").read_text("utf-8")
    assert "0002 | 0:00.0 (does not open its take)" in dossier


def test_running_again_leaves_nothing_old(project):
    work(project)
    write_brief(project, "vol01")
    write_brief(project, "vol01", ["07"])
    folder = paths.private_dir(project, "vol01")
    assert sorted(p.name for p in folder.iterdir()) == ["07.md", "batches.json", "tracks.md"]


def test_batches_are_about_an_hour_and_keep_the_order(project, monkeypatch):
    from fullcast.music import brief, placing

    minutes = {"01": 25, "02": 30, "03": 20, "04": 50, "05": 15}
    monkeypatch.setattr(brief, "_voice", lambda p, v, c: (
        (), placing.Voice(minutes[c] * 60 * S, ()), False))  # fmt: skip
    assert batches(project, "vol01", list(minutes)) == [["01", "02"], ["03", "04"], ["05"]]
