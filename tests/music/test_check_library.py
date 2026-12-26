"""``check_library``: the catalogue's files and decodings, and the sheets, one test per code."""

from __future__ import annotations

import hashlib
import json

import pytest

from fullcast.music import paths
from fullcast.music.check import RULES, check_library
from fullcast.music.settings import DEFAULT_SETTINGS
from music_builder import light, write_settings

S = 48000
TASK_11_CODES = {
    "file_missing": "error", "file_changed": "error", "sheet_orphan": "error",
    "sheet_invalid": "error", "sheet_arrivals_outside": "error",
    "sheet_track_unknown": "error", "sheet_grid_invalid": "error",
    "decoded_missing": "warning", "sheet_missing": "warning",
}  # fmt: skip


def library(project, tmp_path, *tracks: str, seconds: float = 60.0, decoded: bool = False):
    """The catalogue with ``tracks`` whose files exist outside the project (one of 10 bytes
    each, named like a title), each with a sheet saying nothing."""
    outside = tmp_path / "outside" / "secret-mill-album"
    outside.mkdir(parents=True, exist_ok=True)
    entries = []
    for track in tracks:
        audio = outside / f"secret-mill-{track}.flac"
        audio.write_bytes(b"x" * 10)
        entry = {"id": track, "name": audio.name, "folder": outside.name,
                 "title": "Secret Mill", "seconds": seconds,
                 "files": [{"path": audio.as_posix(),
                            "sha256": hashlib.sha256(track.encode()).hexdigest(),
                            "size": 10}]}  # fmt: skip
        if decoded:
            entry["decoded"] = {"rate": S, "channels": 2, "bits": 16,
                                "samples": int(seconds * S), "pcm_sha256": "d" * 64}  # fmt: skip
            put = paths.decoded_path(project, track)
            put.parent.mkdir(parents=True, exist_ok=True)
            put.write_bytes(b"fLaC")
        entries.append(entry)
        sheet(project, track, {"format": 1})
    top = max(int(t[1:]) for t in tracks) + 1
    paths.library_path(project).write_text(
        json.dumps({"format": 1, "next": top, "tracks": entries}), encoding="utf-8"
    )
    return outside


def sheet(project, track: str, data) -> None:
    path = paths.sheet_path(project, track)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(data if isinstance(data, str) else json.dumps(data), encoding="utf-8")


def codes(project) -> list[tuple[str, str]]:
    found = check_library(project)
    for finding in found:
        assert finding.level == RULES[finding.code], finding
    return [(f.code, f.text) for f in found]


@pytest.fixture
def work(project, tmp_path):
    write_settings(project)
    library(project, tmp_path, "t0001", "t0002")
    return project


def test_rules_of_task_11():
    assert {code: RULES[code] for code in TASK_11_CODES} == TASK_11_CODES


def test_a_sound_library_has_no_finding(work):
    assert codes(work) == []


def test_rule_file_missing(work, tmp_path):
    (tmp_path / "outside" / "secret-mill-album" / "secret-mill-t0001.flac").unlink()
    assert [c for c, _ in codes(work)] == ["file_missing"]


def test_rule_file_changed(work, tmp_path):
    (tmp_path / "outside" / "secret-mill-album" / "secret-mill-t0002.flac").write_bytes(b"y")
    (found,) = codes(work)
    assert found[0] == "file_changed" and "t0002: files[0] is 1 bytes" in found[1]


def test_rule_sheet_orphan(work):
    sheet(work, "t0009", {"format": 1})
    assert [c for c, _ in codes(work)] == ["sheet_orphan"]


def test_rule_sheet_invalid(work):
    sheet(work, "t0001", {"format": 1, "vocals": "humming", "energy": 7})
    (found,) = codes(work)
    assert found[0] == "sheet_invalid" and "2 problem(s)" in found[1]


def test_rule_sheet_arrivals_outside(work):
    sheet(work, "t0001", {"format": 1, "forbidden_arrivals": [[10.0, 12.0], [58.0, 66.0]]})
    (found,) = codes(work)
    assert found[0] == "sheet_arrivals_outside" and "forbidden_arrivals[1]" in found[1]


def test_rule_sheet_track_unknown(work):
    sheet(work, "t0001", {"format": 1, "same_theme_as": ["t0002"], "excerpt_of": "t0007",
                          "distinct_from": ["t0008"]})  # fmt: skip
    assert sorted(t for c, t in codes(work) if c == "sheet_track_unknown") == [
        "music/sheets/t0001.json: distinct_from names t0008, not in the catalogue",
        "music/sheets/t0001.json: excerpt_of names t0007, not in the catalogue",
    ]


def test_rule_sheet_grid_invalid(work):
    span = {"bpm": 120.0, "beats_per_bar": 4}
    sheet(work, "t0001", {"format": 1, "grid": [
        {**span, "from_s": 0.0, "to_s": 30.0, "downbeat_s": 0.0},
        {**span, "from_s": 20.0, "to_s": 50.0, "downbeat_s": 20.0},  # overlaps the first
        {**span, "from_s": 50.0, "to_s": 70.0, "downbeat_s": 50.0},  # past the end (60 s)
    ]})  # fmt: skip
    found = codes(work)
    assert [c for c, _ in found] == ["sheet_grid_invalid", "sheet_grid_invalid"]
    assert "grid[1] starts at 20 s" in found[0][1] and "grid[2] ends at 70 s" in found[1][1]


def test_rule_decoded_missing(project, tmp_path):
    write_settings(project)
    library(project, tmp_path, "t0001", decoded=True)
    assert codes(project) == []
    paths.decoded_path(project, "t0001").unlink()
    ((code, text),) = codes(project)
    assert code == "decoded_missing" and text.startswith("1 decoding(s) not on the disk")
    listed = project.root / "build/music/check/decoded_missing.txt"
    assert "build/music/check/decoded_missing.txt" in text
    assert listed.read_text("utf-8") == "t0001\n"
    paths.decoded_path(project, "t0001").write_bytes(b"fLaC")
    assert codes(project) == [] and not listed.exists()  # an empty list is removed


def test_rule_sheet_missing(work):
    paths.sheet_path(work, "t0002").unlink()
    paths.sheet_path(work, "t0001").unlink()
    ((code, text),) = codes(work)  # one line for every track without a sheet
    assert code == "sheet_missing" and text.startswith("2 track(s) without a sheet")
    listed = work.root / "build/music/check/sheet_missing.txt"
    assert listed.read_text("utf-8") == "t0001\nt0002\n"


def test_rule_sheet_not_heard(work):
    sheet(work, "t0002", {"format": 1, "described_by": "ai", "description": "Invented."})
    ((code, text),) = codes(work)  # back on the full path, the owner has these to hear
    assert code == "sheet_not_heard" and text.startswith("1 sheet(s) described by the AI")
    listed = work.root / "build/music/check/sheet_not_heard.txt"
    assert listed.read_text("utf-8") == "t0002\n"
    write_settings(work, light())
    assert codes(work) == [] and not listed.exists()


def test_where_the_agent_describes_a_missing_sheet_is_listed_without_a_warning(work):
    paths.sheet_path(work, "t0002").unlink()
    write_settings(work, light())
    assert codes(work) == []
    listed = work.root / "build/music/check/sheet_missing.txt"
    assert listed.read_text("utf-8") == "t0002\n"
    write_settings(work, light(described_by="owner"))  # the other key says nothing of it
    assert [c for c, _ in codes(work)] == ["sheet_missing"]


def test_a_sheet_names_who_described_it(work):
    sheet(work, "t0001", {"format": 1, "described_by": "me"})
    ((code, _),) = codes(work)
    assert code == "sheet_invalid"


def faults(project, tmp_path) -> None:
    """A missing file named like a title, and a sheet refused for a key of the story."""
    (tmp_path / "outside" / "secret-mill-album" / "secret-mill-t0001.flac").unlink()
    sheet(project, "t0002", {"format": 1, "secret-mill-key": "Secret Mill weeps",
                             "description": "Secret Mill", "vocals": "humming"})  # fmt: skip


def test_past_the_boundary_no_file_name_nor_sheet_text(work, tmp_path):
    faults(work, tmp_path)
    found = check_library(work)
    assert {f.code for f in found} == {"file_missing", "sheet_invalid"}
    for finding in found:
        assert "secret" not in finding.text.lower(), finding.text
        assert "[details: build/private/" in finding.text
    # the boundary kept, the owner lets t0001 show: its detail shows, t0002's does not
    paths.settings_path(work).write_text(
        DEFAULT_SETTINGS.replace("shown = []", 'shown = ["t0001"]'), encoding="utf-8"
    )
    texts = {f.code: f.text for f in check_library(work)}
    assert "secret-mill-t0001.flac" in texts["file_missing"]
    assert "secret" not in texts["sheet_invalid"].lower()
