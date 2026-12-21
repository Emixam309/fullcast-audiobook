"""``render_volume`` against the fake worker: chapter by chapter, in the book's order."""

from __future__ import annotations

import json

import pytest

from fullcast.events import write_control
from fullcast.music import paths
from fullcast.music.mixes import is_fresh, part_path
from fullcast.music.paths import MusicError
from fullcast.music.render import render_volume
from fullcast.session import StopRequested
from music_builder import FakeSessions, cue, mixable, plan_data, write_plan


class Events:
    """Collects the events; ``then`` runs after each one."""

    def __init__(self, then=None) -> None:
        self.seen: list[tuple[str, dict]] = []
        self.then = then

    def emit(self, kind, volume=None, **fields):
        self.seen.append((kind, fields))
        if self.then:
            self.then(kind)


def render(project, fake, chapters=None, events=None):
    lines: list[str] = []
    report = render_volume(project, "vol01", chapters, open_session=fake, out=lines.append,
                           events=events or Events())  # fmt: skip
    return report, lines


def test_two_chapters_in_order_in_one_session_then_nothing_again(project, tmp_path):
    mixable(project, chapters=("08", "07"))
    fake = FakeSessions(tmp_path)
    events = Events()
    report, _ = render(project, fake, events=events)
    assert report.rendered == ("07", "08") and report.kept == ()
    assert fake.opened == 1
    outputs = [i["output"] for r in fake.requests("music_render") for i in r["params"]["items"]]
    assert [o.endswith(f"build/chapters/vol01/{c}.mix.flac.part") for c, o in
            zip(("07", "08"), outputs, strict=True)] == [True, True]  # fmt: skip
    assert [k for k, _ in events.seen] == ["music_chapter_done"] * 2
    assert events.seen[0][1]["chapter"] == 7 and events.seen[0][1]["cues"] == 1
    assert is_fresh(project, "vol01", "07") and is_fresh(project, "vol01", "08")

    again, _ = render(project, fake)
    assert again.rendered == () and again.kept == ("07", "08")
    write_plan(project, plan_data(cue(gain_db=-4.0), chapter="08"), chapter="08")
    third, _ = render(project, fake)
    assert third.rendered == ("08",) and third.kept == ("07",)


def test_a_part_left_by_an_interrupted_rendering_does_not_matter(project, tmp_path):
    mixable(project)
    part = part_path(project, "vol01", "07")
    part.parent.mkdir(parents=True, exist_ok=True)
    part.write_bytes(b"half a mix")
    report, _ = render(project, FakeSessions(tmp_path))
    assert report.rendered == ("07",) and not part.exists()


def test_a_plan_in_error_stops_before_any_rendering(project, tmp_path):
    mixable(project, chapters=("07", "08"))
    write_plan(project, plan_data(cue(why=" "), chapter="08"), chapter="08")
    fake, events = FakeSessions(tmp_path), Events()
    with pytest.raises(MusicError, match="fullcast music render vol01"):
        render(project, fake, events=events)
    assert fake.opened == 0
    assert events.seen == [("music_plan_refused", {"chapter": 8, "errors": 1})]
    assert not paths.mix_path(project, "vol01", "07").exists()


def test_a_stop_asked_between_two_chapters_is_honoured(project, tmp_path):
    mixable(project, chapters=("07", "08"))
    events = Events(then=lambda kind: write_control(project, "stop"))
    with pytest.raises(StopRequested):
        render(project, FakeSessions(tmp_path), events=events)
    assert is_fresh(project, "vol01", "07")
    assert not paths.mix_path(project, "vol01", "08").exists()


def test_past_the_boundary_only_numbers_ids_and_paths_come_out(project, tmp_path):
    mixable(project, volume="vol03", chapters=("07",), text="Zanzibarine said this.",
            why="Zanzibarine weeps.")  # fmt: skip
    write_plan(project, plan_data(cue(why="Zanzibarine weeps."), cue("bad", segment="0002",
                                  why="Zanzibarine again."), volume="vol03"),
               "vol03")  # fmt: skip
    lines: list[str] = []
    with pytest.raises(MusicError) as refused:
        render_volume(project, "vol03", None, open_session=FakeSessions(tmp_path),
                      out=lines.append)  # fmt: skip
    write_plan(project, plan_data(cue(why="Zanzibarine weeps."), volume="vol03"), "vol03")
    render_volume(project, "vol03", None, open_session=FakeSessions(tmp_path / "2"),
                  out=lines.append)  # fmt: skip
    said = "\n".join(lines) + refused.value.render()
    said += project.events_path.read_text("utf-8")
    said += paths.mix_info_path(project, "vol03", "07").read_text("utf-8")
    assert "overlap" in said and "mixed" in said
    for word in ("Zanzibarine", "Mill on the Hill", "the-mill-on-the-hill", "invented-album"):
        assert word not in said
    logged = [json.loads(x) for x in project.events_path.read_text("utf-8").splitlines()]
    assert [e["chapter"] for e in logged if e["kind"] == "music_chapter_done"] == [7]


def test_an_overlap_is_refused_at_the_first_rendering_once_the_tracks_are_decoded(
    project, tmp_path
):
    """Before decoding, the overlap is only an estimated warning; decoded, it is an error."""
    import hashlib

    mixable(project)
    track = tmp_path / "album" / "mill.flac"
    track.parent.mkdir()
    track.write_bytes(b"m" * 300)
    entry = {"id": "t0001", "name": "mill.flac", "folder": "album", "seconds": 10.0,
             "files": [{"path": track.as_posix(), "size": 300,
                        "sha256": hashlib.sha256(track.read_bytes()).hexdigest()}]}  # fmt: skip
    paths.library_path(project).write_text(
        json.dumps({"format": 1, "next": 2, "tracks": [entry]}), encoding="utf-8"
    )
    paths.decoded_path(project, "t0001").unlink()
    write_plan(project, plan_data(cue(), cue("second", segment="0002")))
    fake, events = FakeSessions(tmp_path), Events()
    with pytest.raises(MusicError, match="error"):
        _, lines = render(project, fake, events=events)
    assert fake.requests("music_decode") and not fake.requests("music_render")
    assert events.seen == [("music_plan_refused", {"chapter": 7, "errors": 1})]
    assert not paths.mix_path(project, "vol01", "07").exists()


def test_too_little_room_refuses_before_any_rendering_with_both_numbers(project, tmp_path):
    mixable(project)
    fake = FakeSessions(tmp_path)
    lines: list[str] = []
    with pytest.raises(MusicError) as refused:
        render_volume(project, "vol01", None, open_session=fake, out=lines.append,
                      events=Events(), free=lambda p: 1000)  # fmt: skip
    text = refused.value.render()
    assert "1000 free" in text and "bytes needed" in text
    assert not fake.requests("music_render")
    report = render_volume(project, "vol01", None, open_session=fake, out=lines.append,
                           events=Events(), free=lambda p: 10**12)  # fmt: skip
    assert report.rendered == ("07",)
    assert any("1 chapter(s) to mix, about" in line and "free" in line for line in lines)


def test_a_sheet_refused_stops_before_any_decoding_or_rendering(project, tmp_path):
    mixable(project, chapters=("07", "08"))
    sheet = paths.sheet_path(project, "t0001")
    sheet.parent.mkdir(parents=True)
    sheet.write_text('{"format": 1, "vocals": "humming"}', encoding="utf-8")
    fake = FakeSessions(tmp_path)
    with pytest.raises(MusicError):
        render(project, fake)
    assert fake.opened == 0 and fake.requests() == []
    assert not paths.mix_path(project, "vol01", "07").exists()
