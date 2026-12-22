"""The same melody in two tracks: the pass, the hints, the reader, the display (fake worker)."""

# ruff: noqa: F811 - the fixture ``work`` is imported, then asked for by its name
from __future__ import annotations

import json

import pytest
from test_analyze_command import work  # noqa: F401 - two invented tracks, t0001 and t0002
from test_hints import analyze, chroma, sheet, use

from fullcast import cli
from fullcast.music import paths
from fullcast.music.hints import hints_path, load_hints, variants
from fullcast.music.library import load_library

PAIR = "music-seconds=10,music-variants=t0001+t0002"


def found(project, track: str) -> list[dict]:
    return load_hints(project, track)["variants"]


def side(other: str, semitones: int, at_s: float, other_at_s: float) -> dict:
    return {"track": other, "score": 0.46, "transposition": semitones, "at_s": at_s,
            "other_at_s": other_at_s}  # fmt: skip


ONE = side("t0002", 3, 12.0, 40.0)
TWO = side("t0001", -3, 40.0, 12.0)


def test_both_sides_are_written_each_from_its_own_track(work, tmp_path, monkeypatch, capsys):
    fake = use(monkeypatch, tmp_path, PAIR)
    code, said = analyze(work, capsys, "--all", "--variants")
    assert code == 0, said
    assert "variants: 2 track(s) measured, 0 up to date or not measured" in said
    assert found(work, "t0001") == [ONE] and found(work, "t0002") == [TWO]
    assert [r["op"] for r in fake.requests()] == ["music_decode", "music_hints", "music_variants"]
    assert not list(paths.music_dir(work).rglob("sheets/*"))


def test_it_runs_without_the_gpu_and_a_second_run_opens_no_session(
    work, tmp_path, monkeypatch, capsys
):
    use(monkeypatch, tmp_path / "first", PAIR)
    code, said = analyze(work, capsys, "--all", "--variants", "--no-gpu")
    assert code == 0, said
    fake = use(monkeypatch, tmp_path / "second", PAIR)
    code, said = analyze(work, capsys, "--all", "--variants")
    assert code == 0 and fake.opened == 0
    assert "variants: 0 track(s) measured, 2 up to date or not measured" in said


def test_a_new_track_is_compared_with_the_known_ones(work, tmp_path, monkeypatch, capsys):
    use(monkeypatch, tmp_path / "first", PAIR)
    analyze(work, capsys, "t0001", "--variants")
    assert found(work, "t0001") == []
    fake = use(monkeypatch, tmp_path / "second", PAIR)
    analyze(work, capsys, "t0002", "--variants")
    (request,) = fake.requests("music_variants")
    assert [i["id"] for i in request["params"]["items"]] == ["t0002"]
    assert "t0001" in [k["id"] for k in request["params"]["known"]]
    assert found(work, "t0001") == [ONE] and found(work, "t0002") == [TWO]


def test_a_track_that_cannot_be_measured_is_said_and_measured_next(
    work, tmp_path, monkeypatch, capsys
):
    use(monkeypatch, tmp_path / "first")
    analyze(work, capsys, "--all", "--no-gpu")
    use(monkeypatch, tmp_path / "second", PAIR + ",item-error=t0002")
    code, said = analyze(work, capsys, "--all", "--variants")
    assert code == 0 and "t0002: variants not measured (failed)" in said
    assert found(work, "t0001") == [] and found(work, "t0002") is None
    use(monkeypatch, tmp_path / "third", PAIR)
    analyze(work, capsys, "--all", "--variants")
    assert found(work, "t0001") == [ONE] and found(work, "t0002") == [TWO]


def test_hints_of_before_read_as_never_measured_and_nothing_else_loses_the_variants(
    work, tmp_path, monkeypatch, capsys
):
    use(monkeypatch, tmp_path / "first")
    analyze(work, capsys, "--all", "--no-gpu")
    old = load_hints(work, "t0001")
    del old["variants"]  # written by an earlier version
    hints_path(work, "t0001").write_text(json.dumps(old), "utf-8")
    assert variants(work, "t0001") == []
    use(monkeypatch, tmp_path / "second")
    analyze(work, capsys, "t0001", "--no-gpu")
    assert load_hints(work, "t0001") == {**old, "variants": None}
    use(monkeypatch, tmp_path / "third", PAIR)
    analyze(work, capsys, "--all", "--variants")
    # composed again (sung, instruments), then measured again (its chroma came after)
    use(monkeypatch, tmp_path / "fourth")
    analyze(work, capsys, "--all", "--no-gpu")
    for track in ("t0001", "t0002"):
        chroma(work, track)
    analyze(work, capsys, "--all", "--no-gpu")
    assert load_hints(work, "t0001")["twins"]  # measured again, with its chroma
    assert found(work, "t0001") == [ONE] and found(work, "t0002") == [TWO]
    # a new decoding of the track does lose them
    path = paths.library_path(work)
    data = json.loads(path.read_text("utf-8"))
    data["tracks"][0]["decoded"]["pcm_sha256"] = "e" * 64
    path.write_text(json.dumps(data), "utf-8")
    analyze(work, capsys, "t0001", "--no-gpu")
    assert found(work, "t0001") is None
    fake = use(monkeypatch, tmp_path / "fifth", PAIR)
    analyze(work, capsys, "t0001", "--variants")
    assert fake.requests("music_variants") and found(work, "t0001") == [ONE]
    assert load_library(work).get("t0001").decoded.pcm_sha256 == "e" * 64
    assert found(work, "t0002") == [TWO]


def open_of(project, track: str) -> list[str]:
    return [v["track"] for v in variants(project, track)]


@pytest.mark.parametrize("holder", ["t0001", "t0002"])
@pytest.mark.parametrize("field", ["same_theme_as", "same_as", "excerpt_of", "distinct_from"])
def test_a_pair_the_owner_spoke_of_is_no_longer_open(
    work, tmp_path, monkeypatch, capsys, field, holder
):
    use(monkeypatch, tmp_path, PAIR)
    analyze(work, capsys, "--all", "--variants")
    assert open_of(work, "t0001") == ["t0002"] and open_of(work, "t0002") == ["t0001"]
    other = "t0002" if holder == "t0001" else "t0001"
    sheet(work, holder, **{field: other if field == "excerpt_of" else [other]})
    assert open_of(work, "t0001") == [] and open_of(work, "t0002") == []
    assert found(work, "t0001")  # the raw measure stays


def test_a_pair_of_one_group_is_not_open(work, tmp_path, monkeypatch, capsys):
    use(monkeypatch, tmp_path, PAIR)
    analyze(work, capsys, "--all", "--variants")
    path = paths.library_path(work)
    data = json.loads(path.read_text("utf-8"))
    data["tracks"][1]["same_as"] = "t0001"
    path.write_text(json.dumps(data), "utf-8")
    assert open_of(work, "t0001") == []


def show(project, capsys, track: str) -> str:
    assert cli.main(["music", "show", track, "--project", str(project.root)]) == 0
    return capsys.readouterr().out


def test_show_gives_the_same_melody_or_how_to_measure(work, tmp_path, monkeypatch, capsys):
    use(monkeypatch, tmp_path / "first")
    analyze(work, capsys, "--all", "--no-gpu")
    never = "same melody: not measured (fullcast music analyze t0001 --variants)"
    assert never in show(work, capsys, "t0001")
    use(monkeypatch, tmp_path / "second", PAIR)
    analyze(work, capsys, "--all", "--variants")
    said = show(work, capsys, "t0001")
    assert "same melody: t0002 (0.46, 3 semitones higher, at 12 s here and 40 s there)" in said
    said = show(work, capsys, "t0002")
    assert "same melody: t0001 (0.46, 3 semitones lower, at 40 s here and 12 s there)" in said
    sheet(work, "t0001", distinct_from=["t0002"])
    assert "same melody: none" in show(work, capsys, "t0001")


@pytest.mark.parametrize(("semitones", "said"), [(0, "same key"), (1, "1 semitone higher"),
                                                 (-1, "1 semitone lower"),
                                                 (6, "6 semitones higher")])  # fmt: skip
def test_the_transposition_in_words(semitones, said):
    from fullcast.music.commands import _transposed

    assert _transposed(semitones) == said
