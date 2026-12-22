"""The hints of a track: what is measured without a new model (fake worker)."""

# ruff: noqa: F811 - the fixture ``work`` is imported, then asked for by its name
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest
from test_analyze_command import work  # noqa: F401 - two invented tracks, t0001 and t0002

from fullcast import cli
from fullcast.music import paths, sessions
from fullcast.music.hints import hints_path, load_hints, measure, twins
from fullcast.music.library import load_library
from fullcast.music.recognize import chroma_path
from fullcast.music.vocals import proposal_path
from fullcast.review.requests import RequestStore
from music_builder import FakeSessions

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "review"))
from request_builder import choice_sounds_spec  # noqa: E402

TWINS = "music-seconds=10,music-twins=t0001+t0002"


def use(monkeypatch, tmp_path, scenario=TWINS) -> FakeSessions:
    fake = FakeSessions(tmp_path, scenario)
    monkeypatch.setattr(sessions, "default_session", lambda: fake)
    return fake


def analyze(project, capsys, *words) -> tuple[int, str]:
    code = cli.main(["music", "analyze", *words, "--project", str(project.root)])
    captured = capsys.readouterr()
    return code, captured.out + captured.err


def chroma(project, track: str) -> None:
    path = chroma_path(project, track)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"\x93NUMPY")


def sheet(project, track: str, **fields) -> None:
    path = paths.sheet_path(project, track)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"format": 1, **fields}), encoding="utf-8")


def pair(project, track: str) -> list[str]:
    return [t["track"] for t in twins(project, track)]


def test_analyze_ends_with_the_hints_and_writes_nothing_under_music(
    work,
    tmp_path,
    monkeypatch,
    capsys,
):
    fake = use(monkeypatch, tmp_path)
    for track in ("t0001", "t0002"):
        chroma(work, track)
    sheet(work, "t0001", mood=["calm"])
    before = {p: p.read_bytes() for p in paths.music_dir(work).rglob("*") if p.is_file()}
    code, said = analyze(work, capsys, "--all", "--no-gpu")
    assert code == 0, said
    assert "hints: 2 track(s) measured, 0 up to date or not measured" in said
    pcm = load_library(work).get("t0001").decoded.pcm_sha256
    assert load_hints(work, "t0001") == {
        "format": 1, "track": "t0001", "pcm_sha256": pcm,
        "energy": {"lufs": -18.0, "attacks_per_s": 2.0}, "sung": None, "instruments": None,
        "variants": None,
        "twins": [{"track": "t0002", "correlation": 0.95}],
    }  # fmt: skip
    (request,) = fake.requests("music_hints")
    assert request["params"]["items"][0]["chroma"].endswith("t0001.chroma.npy")
    after = {p: p.read_bytes() for p in paths.music_dir(work).rglob("*") if p.is_file()}
    changed = {p.name for p, data in after.items() if before.get(p) != data}
    assert changed <= {".lock", "library.json", "t0001.json", "t0002.json"}
    assert {p.parent.name for p in set(after) - set(before)} <= {"analysis", "music"}
    assert after[paths.sheet_path(work, "t0001")] == before[paths.sheet_path(work, "t0001")]
    assert not paths.sheet_path(work, "t0002").exists()


def test_no_command_writes_a_sheet_not_even_a_submitted_answer(
    work,
    tmp_path,
    monkeypatch,
    capsys,
):
    use(monkeypatch, tmp_path)
    for track in ("t0001", "t0002"):
        chroma(work, track)
    sheet(work, "t0001", mood=["calm"])

    def sheets() -> dict[str, bytes]:
        return {p.name: p.read_bytes() for p in paths.sheet_path(work, "t0001").parent.iterdir()}

    before = sheets()
    analyze(work, capsys, "--all", "--no-gpu")
    for words in (["show", "t0001"], ["check"]):
        cli.main(["music", *words, "--project", str(work.root)])
    store = RequestStore(work)
    rid = store.create({**choice_sounds_spec(work.root), "anonymous": True})
    store.submit(rid, {"items": {"t0001-t0002": {"chosen": ["same_theme"]}}})
    assert sheets() == before


def test_a_second_run_opens_no_session_and_a_change_measures_again(
    work,
    tmp_path,
    monkeypatch,
    capsys,
):
    use(monkeypatch, tmp_path / "first")
    analyze(work, capsys, "t0001", "--no-gpu")
    assert load_hints(work, "t0001")["twins"] is None  # no chroma yet
    said: list[str] = []
    fake = FakeSessions(tmp_path / "second", TWINS)
    measure(work, fake, ["t0001", "t0002"], out=said.append)  # t0002 is not decoded
    assert fake.opened == 0
    assert said == ["hints: 0 track(s) measured, 2 up to date or not measured"]
    chroma(work, "t0001")
    measure(work, fake, ["t0001"], out=said.append)
    assert fake.opened == 1 and load_hints(work, "t0001")["twins"] == []
    path = paths.library_path(work)
    data = json.loads(path.read_text("utf-8"))
    data["tracks"][0]["decoded"]["pcm_sha256"] = "e" * 64
    path.write_text(json.dumps(data), "utf-8")
    assert load_hints(work, "t0001") is None  # of another decoding
    measure(work, fake, ["t0001"], out=said.append)
    assert fake.opened == 2 and load_hints(work, "t0001")["pcm_sha256"] == "e" * 64


def test_a_new_track_adds_the_pair_on_both_sides(work, tmp_path, monkeypatch, capsys):
    use(monkeypatch, tmp_path / "first")
    chroma(work, "t0001")
    analyze(work, capsys, "t0001", "--no-gpu")
    assert load_hints(work, "t0001")["twins"] == []
    chroma(work, "t0002")
    use(monkeypatch, tmp_path / "second")
    analyze(work, capsys, "t0002", "--no-gpu")
    for one, other in (("t0001", "t0002"), ("t0002", "t0001")):
        assert load_hints(work, one)["twins"] == [{"track": other, "correlation": 0.95}]


@pytest.mark.parametrize("holder", ["t0001", "t0002"])
@pytest.mark.parametrize("field", ["same_theme_as", "same_as", "excerpt_of", "distinct_from"])
def test_a_pair_the_owner_spoke_of_is_no_longer_open(
    work,
    tmp_path,
    monkeypatch,
    capsys,
    field,
    holder,
):
    use(monkeypatch, tmp_path)
    for track in ("t0001", "t0002"):
        chroma(work, track)
    analyze(work, capsys, "--all", "--no-gpu")
    assert pair(work, "t0001") == ["t0002"] and pair(work, "t0002") == ["t0001"]
    other = "t0002" if holder == "t0001" else "t0001"
    sheet(work, holder, **{field: other if field == "excerpt_of" else [other]})
    assert pair(work, "t0001") == [] and pair(work, "t0002") == []
    assert load_hints(work, "t0001")["twins"]  # the raw measure stays


def test_a_pair_of_one_group_of_the_catalogue_is_not_open(
    work,
    tmp_path,
    monkeypatch,
    capsys,
):
    use(monkeypatch, tmp_path)
    for track in ("t0001", "t0002"):
        chroma(work, track)
    analyze(work, capsys, "--all", "--no-gpu")
    path = paths.library_path(work)
    data = json.loads(path.read_text("utf-8"))
    data["tracks"][1]["same_as"] = "t0001"
    path.write_text(json.dumps(data), "utf-8")
    assert pair(work, "t0001") == []


@pytest.mark.parametrize(
    ("words", "probable"), [(None, None), (4, False), (5, True)], ids=["unmeasured", "few", "five"]
)
def test_probably_sung_needs_a_voice_and_words(
    work,
    tmp_path,
    monkeypatch,
    capsys,
    words,
    probable,
):
    scenario = f"music-seconds=10,music-voice-share=0.3,music-words={words or 0}"
    if words is None:
        scenario += ",item-error=build/music/vocals/tmp/t0001.voice.flac"
    use(monkeypatch, tmp_path, scenario)
    code, said = analyze(work, capsys, "t0001", "--vocals")
    assert code == 0, said
    assert load_hints(work, "t0001")["sung"] == {
        "probable": probable, "voice_share": 0.3, "words": words,
        "language": None if words is None else "en",
    }  # fmt: skip


def test_sung_is_composed_again_without_a_session(
    work,
    tmp_path,
    monkeypatch,
    capsys,
):
    use(monkeypatch, tmp_path / "first", "music-seconds=10")
    analyze(work, capsys, "t0001", "--no-gpu")
    pcm = load_hints(work, "t0001")["pcm_sha256"]
    proposal = {"format": 1, "track": "t0001", "pcm_sha256": pcm, "sung": False,
                "voice_share": 0.01, "vocal_free": []}  # fmt: skip
    proposal_path(work, "t0001").parent.mkdir(parents=True, exist_ok=True)
    proposal_path(work, "t0001").write_text(json.dumps(proposal), "utf-8")
    fake = FakeSessions(tmp_path / "second")
    measure(work, fake, ["t0001"], out=lambda line: None)
    assert fake.opened == 0
    assert load_hints(work, "t0001")["sung"] == {
        "probable": False, "voice_share": 0.01, "words": None, "language": None,
    }  # fmt: skip


def test_a_track_that_cannot_be_measured_is_said_and_keeps_its_analysis(
    work,
    tmp_path,
    monkeypatch,
    capsys,
):
    use(monkeypatch, tmp_path / "first")
    analyze(work, capsys, "t0001", "--no-gpu")
    hints_path(work, "t0001").unlink()
    use(monkeypatch, tmp_path / "second", "music-seconds=10,item-error=t0001")
    code, said = analyze(work, capsys, "t0001", "--no-gpu")
    assert code == 0 and "t0001: no hints (failed)" in said
    assert paths.analysis_path(work, "t0001").is_file()
    assert not hints_path(work, "t0001").exists()
    for planted in ("mill-on-the-hill", "invented-album"):
        assert planted not in said
