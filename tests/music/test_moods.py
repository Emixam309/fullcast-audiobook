"""Mood learned from the source's usages, and the control of a plan against the text
(invented text, planted prints, fake worker)."""

# ruff: noqa: F811 - the fixture ``work`` is imported, then asked for by its name
from __future__ import annotations

import json

import numpy as np
from test_analyze_command import work  # noqa: F401 - two invented tracks, t0001 and t0002
from test_hints import analyze, use

from fullcast import cli
from fullcast.annotation.model import Annotation, Segment, annotation_to_json
from fullcast.music import instruments, moods, paths
from fullcast.music.check import check_chapter, has_errors
from music_builder import (
    FakeSessions,
    cue,
    kept,
    plan_data,
    write_annotation,
    write_plan,
    write_registry,
    write_settings,
    write_tracks,
    write_voice,
)

S = 48000
JOYFUL, QUIET = [1.0, 0.0], [0.0, 1.0]


def ids(count: int) -> list[str]:
    return [f"{i + 1:04d}" for i in range(count)]


def chapter_text(project, family: str, volume="vol01", chapter="05", count=4,
                 text="Words said here.") -> None:  # fmt: skip
    segments = tuple(
        Segment(i, n, "narr", text, voice="narrator", family=family)
        for n, i in enumerate(ids(count), 1)
    )
    annotation = Annotation(volume, chapter, project.language, "abc", segments)
    path = project.annotations_dir / volume / f"{chapter}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(annotation_to_json(annotation), encoding="utf-8")


def scene(track="t0001", track_from=0.0, seconds=60.0, volume="vol01", chapter="05",
          segments=("0001", "0004")) -> dict:  # fmt: skip
    return {"source": "show", "media_item": "e01", "start": 10.0, "end": 10.0 + seconds,
            "track": track, "track_from": track_from, "volume": volume, "chapter": chapter,
            "from_segment": segments[0], "to_segment": segments[1], "confidence": 0.9,
            "anchors": []}  # fmt: skip


def scenes(project, *found: dict) -> None:
    path = paths.music_dir(project) / "scenes.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"format": 1, "scenes": list(found)}), "utf-8")


def prints(project, track: str, rows: list, pcm: str = "d" * 64) -> None:
    path = instruments.prints_path(project, track)
    path.parent.mkdir(parents=True, exist_ok=True)
    np.save(instruments.prints_path(project, track, "npy"), np.asarray(rows, dtype=np.float32))
    path.write_text(json.dumps({
        "format": 1, "track": track, "pcm_sha256": pcm,
        "model": {"name": "instruments", "revision": instruments.REVISION},
        "instruments": [], "print": rows[0], "starts": [5.0 * k for k in range(len(rows))],
    }), "utf-8")  # fmt: skip


# the track's first 25 s under chapter 05, its last 30 s under chapter 06
TWO_PASSAGES = [scene(seconds=25.0), scene(track_from=30.0, seconds=30.0, chapter="06")]


def learn(project, tmp_path) -> tuple[FakeSessions, list[str]]:
    fake, said = FakeSessions(tmp_path / "moods", "music-seconds=10"), []
    moods.learn(project, fake, out=said.append)
    return fake, said


def planted(project, tmp_path, *, seconds=30, family="joy", text="sadness", volume="vol01",
            found=None, **plan) -> None:  # fmt: skip
    """A track heard in a scene of ``family``, laid under a chapter of ``text`` segments."""
    write_settings(project)
    write_tracks(project, ("t0001", float(seconds), seconds * S))
    prints(project, "t0001", [JOYFUL] * (seconds // 5))
    chapter_text(project, family)
    scenes(project, *([scene()] if found is None else found))
    count = 45
    chapter_text(project, text, volume, "07", count)
    takes = [(2 * i * S, (2 * i + 1) * S, [s]) for i, s in enumerate(ids(count))]
    write_voice(project, takes, rate=S, volume=volume, chapter="07")
    write_plan(project, plan_data(cue(**plan), volume=volume, chapter="07"), volume, "07")


def opposed(project, volume="vol01") -> list:
    return [f for f in check_chapter(project, volume, "07") if f.code == "mood_opposed"]


def test_rule_mood_opposed(project, tmp_path):
    planted(project, tmp_path)
    assert opposed(project) == []  # nothing learned yet
    fake, said = learn(project, tmp_path)
    assert said == ["moods: 1 track(s) learned from 1 passage(s) of the source"]
    (finding,) = opposed(project)
    assert (finding.level, finding.cue, finding.estimated) == ("warning", "mill", False)
    assert finding.text == (
        "computed hint, to be heard: t0001 from 0 s to 30 s of the chapter (from 0 s to 30 s of "
        "the track): the track sounds joy, the text is sadness"
    )
    assert not has_errors(check_chapter(project, "vol01", "07"))
    assert fake.opened == 1


def test_without_scenes_or_prints_no_session_no_line_no_warning(project, tmp_path):
    planted(project, tmp_path)
    learn(project, tmp_path / "a")
    scenes(project)
    assert opposed(project) == []  # no scene left, before any new analyze
    fake, said = learn(project, tmp_path / "b")
    assert (fake.opened, said) == (0, []) and not moods.moods_path(project).exists()
    scenes(project, scene())
    instruments.prints_path(project, "t0001").unlink()
    fake, said = learn(project, tmp_path / "c")
    assert (fake.opened, said, opposed(project)) == (0, [], [])


def test_a_calm_passage_or_under_twenty_seconds_says_nothing(project, tmp_path):
    planted(project, tmp_path, text="calm")
    learn(project, tmp_path / "a")
    assert opposed(project) == []
    planted(project, tmp_path, seconds=19)
    learn(project, tmp_path / "b")
    assert opposed(project) == []


def test_a_loop_takes_the_mood_of_the_instant_really_played(project, tmp_path):
    planted(project, tmp_path, seconds=60, path=["x00001"],
            found=TWO_PASSAGES)  # fmt: skip
    prints(project, "t0001", [JOYFUL] * 5 + [QUIET] * 7)
    chapter_text(project, "calm", chapter="06")
    loop = kept("x00001", "loop", **{"from": 40 * S, "to": 10 * S})
    write_registry(project, loop)
    learn(project, tmp_path)
    first, second = opposed(project)
    assert "from 0 s to 30 s of the chapter (from 0 s to 30 s of the track)" in first.text
    assert "from 40 s to 60 s of the chapter (from 10 s to 30 s of the track)" in second.text


def test_the_end_of_a_track_past_the_last_centre_takes_the_last_window(project, tmp_path):
    planted(project, tmp_path, found=[scene(track_from=31.0, seconds=1.0)])
    prints(project, "t0001", [JOYFUL] * 6)  # centres 5 to 30 s
    _, said = learn(project, tmp_path)
    assert said == ["moods: 1 track(s) learned from 1 passage(s) of the source"]


def test_an_unread_volume_is_never_learned_from(project, tmp_path):
    chapter_text(project, "joy", "vol03", "05", text="Secretline.")
    planted(project, tmp_path, found=[scene(volume="vol03")])
    fake, said = learn(project, tmp_path)
    assert (fake.opened, said) == (0, []) and opposed(project) == []
    scenes(project, scene(), scene(volume="vol03", chapter="05"))
    chapter_text(project, "joy")
    _, said = learn(project, tmp_path / "b")
    assert said == ["moods: 1 track(s) learned from 1 passage(s) of the source"]
    assert "Secretline" not in moods.moods_path(project).read_text("utf-8")
    # the boundary moved back: what was learned past it is not used any more
    text = (project.root / "project.toml").read_text("utf-8")
    (project.root / "project.toml").write_text(text.replace('"vol02"', '"vol00"'), "utf-8")
    assert moods.load_moods(type(project).load(project.root)) is None


def test_the_plan_of_an_unread_volume_shows_no_emotion_nor_instant(project, tmp_path, capsys):
    planted(project, tmp_path, volume="vol03")
    learn(project, tmp_path)
    (finding,) = opposed(project, "vol03")
    assert finding.cue == "#1"
    text = finding.text.split(" [details:")[0]
    assert text == "computed hint, to be heard: one waits for this cue"
    detail = (project.root / finding.text.split("[details: ")[1].rstrip("]")).read_text("utf-8")
    assert "the text is sadness" in detail
    cli.main(["music", "check", "--project", str(project.root)])
    said = capsys.readouterr().out
    assert "mood_opposed" in said and "sadness" not in said and "joy" not in said


def test_made_again_only_when_its_inputs_change(project, tmp_path):
    planted(project, tmp_path)
    learn(project, tmp_path / "a")
    fake, said = learn(project, tmp_path / "b")
    assert (fake.opened, said) == (0, [])
    chapter_text(project, "sadness")  # the scene's annotation changed
    fake, _ = learn(project, tmp_path / "c")
    assert fake.opened == 1 and opposed(project) == []
    scenes(project, scene(segments=("0001", "9999")))  # a segment gone: the scene is left out
    fake, said = learn(project, tmp_path / "d")
    assert (fake.opened, said) == (0, []) and not moods.moods_path(project).exists()


def test_show_joins_the_windows_of_one_group(project, tmp_path, capsys):
    planted(project, tmp_path, seconds=60,
            found=TWO_PASSAGES)  # fmt: skip
    prints(project, "t0001", [JOYFUL] * 5 + [QUIET] * 7)
    chapter_text(project, "tension", chapter="06")

    def show() -> str:
        assert cli.main(["music", "show", "t0001", "--project", str(project.root)]) == 0
        return capsys.readouterr().out

    assert "mood:" not in show()
    learn(project, tmp_path)
    assert ("  mood: joy 0-25 s, tension 25-60 s (learned from 2 passages of the source)\n"
            in show())  # fmt: skip


def test_analyze_ends_by_learning_and_changes_nothing_under_music(
    work, tmp_path, monkeypatch, capsys
):
    use(monkeypatch, tmp_path, "music-seconds=10")
    analyze(work, capsys, "t0001", "--no-gpu")  # decoded, so that prints can be planted
    write_annotation(work, ids(4), chapter="05")
    scenes(work, scene(seconds=10.0))
    pcm = json.loads(paths.library_path(work).read_text("utf-8"))["tracks"][0]["decoded"]
    prints(work, "t0001", [JOYFUL, JOYFUL], pcm["pcm_sha256"])
    sheets = {p: p.read_bytes() for p in paths.music_dir(work).glob("sheets/*")}
    code, said = analyze(work, capsys, "t0001", "--no-gpu")
    assert code == 0, said
    assert said.rstrip().endswith("moods: 1 track(s) learned from 1 passage(s) of the source")
    assert {p: p.read_bytes() for p in paths.music_dir(work).glob("sheets/*")} == sheets
