"""The computed hints as ``fullcast music show`` gives them to the owner: leads to hear."""

from __future__ import annotations

import json

import pytest
from test_show_command import S, music, shown_track

from fullcast.music import brief, hints, instruments, paths, vocals
from music_builder import write_tracks

PCM = "d" * 64


def put(path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data), "utf-8")


def proposal(project, *, sung=True, words=None, pcm=PCM, share=0.41) -> None:
    data = {"format": 1, "track": "t0001", "pcm_sha256": pcm, "sung": sung,
            "voice_share": share, "vocal_free": [[0.0, 4.0]]}  # fmt: skip
    if words is not None:
        data["words"] = {"count": words, "language": "en"}
    put(vocals.proposal_path(project, "t0001"), data)


def measured(project, *, twins=(), lufs=-17.4, pcm=PCM) -> None:
    put(hints.hints_path(project, "t0001"), {
        "format": 1, "track": "t0001", "pcm_sha256": pcm,
        "energy": {"lufs": lufs, "attacks_per_s": 2.3}, "sung": None,
        "twins": None if twins is None else [{"track": t, "correlation": c} for t, c in twins],
    })  # fmt: skip


def two_tracks(project) -> None:
    """t0001 as ``shown_track`` makes it, and a second track of the catalogue."""
    shown_track(project)
    write_tracks(project, ("t0001", 10.0, 10 * S), ("t0002", 10.0, 10 * S))


def block(project, capsys) -> str:
    code, said = music(project, "show", "t0001", capsys=capsys)
    assert code == 0, said
    assert "computed hints, to be heard:" in said
    return said.split("computed hints, to be heard:")[1].split("transitions (")[0]


@pytest.fixture
def unknown(project):
    """The sheet says nothing of the vocals."""
    two_tracks(project)
    put(paths.sheet_path(project, "t0001"), {"format": 1, "description": "Secret flute"})
    return project


@pytest.mark.parametrize(
    ("sung", "words", "line"),
    [
        (True, 37, "sung: probably sung; voice 41%, 37 words, language en"),
        (True, 2, "sung: a voice but few words (a choir?); voice 41%, 2 words, language en"),
        (True, None, "sung: a voice, words not counted; voice 41%"),
        (False, None, "sung: not sung; voice 41%"),
    ],
)
def test_each_sung_case(unknown, capsys, sung, words, line):
    proposal(unknown, sung=sung, words=words)
    measured(unknown)
    said = block(unknown, capsys)
    assert line in said and "without singing: 0-4 s" in said
    assert "energy: -17.4 LUFS, 2.3 attacks per second" in said and "twins: none" in said


def test_vocals_said_by_the_sheet_leaves_the_sung_line_out(project, capsys):
    two_tracks(project)  # its sheet says vocals: none
    proposal(project, words=37)
    measured(project)
    said = block(project, capsys)
    assert "sung:" not in said and "without singing: 0-4 s" in said


def test_open_twins_only_by_id_and_likeness(unknown, capsys):
    measured(unknown, twins=[("t0002", 0.934)])
    assert "twins: t0002 (0.93)" in block(unknown, capsys)
    for field in ("distinct_from", "same_theme_as"):
        put(paths.sheet_path(unknown, "t0001"), {"format": 1, field: ["t0002"]})
        assert "twins: none" in block(unknown, capsys)


def test_twins_not_known_and_a_silent_track(unknown, capsys):
    measured(unknown, twins=None, lufs=None)
    said = block(unknown, capsys)
    assert "energy: silence, 2.3 attacks per second" in said
    assert "twins: not known (no chroma yet)" in said


NEVER = "not measured (fullcast music analyze t0001 --instruments)"


def test_without_hints_one_line_and_a_proposal_still_shows(unknown, capsys):
    said = block(unknown, capsys)
    assert "none computed (fullcast music analyze t0001)" in said and NEVER in said
    assert "analyze t0001 --variants" in said and len(said.strip().splitlines()) == 3
    proposal(unknown, words=9)
    said = block(unknown, capsys)
    assert "probably sung" in said and "none computed" in said


def test_measures_of_another_decoding_are_not_shown(unknown, capsys):
    proposal(unknown, words=9, pcm="e" * 64)
    measured(unknown, pcm="e" * 64)
    said = block(unknown, capsys)
    assert "none computed (fullcast music analyze t0001)" in said
    assert "energy" not in said and "without singing" not in said


def test_past_the_boundary_the_hints_show_without_a_title(unknown, capsys):
    proposal(unknown, words=37)
    measured(unknown, twins=[("t0002", 0.95)])
    code, said = music(unknown, "show", "t0001", capsys=capsys)
    assert "probably sung" in said and "t0002 (0.95)" in said
    for planted in ("Mill on the Hill", "mill-on-the-hill", "invented-album", "Secret flute"):
        assert planted not in said


def test_the_brief_holds_no_hint(project):
    from music_builder import EVEN_IDS, write_annotation

    two_tracks(project)
    write_annotation(project, EVEN_IDS, "vol01", "07")

    def written() -> dict[str, bytes]:
        brief.write_brief(project, "vol01")
        folder = paths.private_dir(project, "vol01")
        return {p.name: p.read_bytes() for p in sorted(folder.iterdir())}

    without = written()
    proposal(project, words=37)
    measured(project, twins=[("t0002", 0.95)])
    for track in ("t0001", "t0002"):
        put(instruments.prints_path(project, track), {
            "format": 1, "track": track, "pcm_sha256": PCM,
            "model": {"name": "instruments", "revision": instruments.REVISION},
            "instruments": [["Harp", 0.4]], "print": [1.0, 0.0], "starts": [0.0],
        })  # fmt: skip
    assert written() == without and "tracks.md" in without
