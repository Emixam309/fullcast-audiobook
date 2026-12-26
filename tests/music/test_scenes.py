"""Scenes of a video source linked to the text of the book: ``music/scenes.json``."""

from __future__ import annotations

import json

import pytest

from fullcast import cli
from fullcast.annotation.model import Annotation, Segment, annotation_to_json
from fullcast.music import brief, media_source, paths
from fullcast.music.recognize import write_cues
from fullcast.music.scenes import LINK_MIN, link, load_scenes, scenes_path, similarity, spoken_text
from media_builder import add_source, media_project
from music_builder import write_settings, write_tracks

HIDDEN = "Quillmarrow"  # said in e02, a media item of vol02 (past the boundary)
SCENE = {  # paragraph -> its text; the scene is told in paragraphs 42 to 50
    42: "Under the lantern burning over the frozen harbour, Ann waited for the boats.",
    44: "The bell of the old tower rang thrice across the water.",
    46: "Bo dragged the heavy chest along the slippery pier.",
    48: "Seagulls screamed above the broken masts of the wreck.",
    50: "At dawn the captain finally answered the signal.",
}
SAID = [  # what the dub says during the use, near the text of the book
    "The lantern burning over the frozen harbour",
    "That bell of the old tower rang thrice",
    "Drag the heavy chest along the slippery pier",
    "Seagulls screamed above the broken masts",
    "The captain answered the signal at dawn",
]


def chapter(project, volume="vol01", number="03"):
    segments = tuple(
        Segment(
            f"{n:04d}",
            n,
            "narr",
            SCENE.get(n, f"Filler {n} of quiet narration."),
            voice="narrator",
            family="calm",
        )  # fmt: skip
        for n in range(1, 81)
    )
    path = project.annotations_dir / volume / f"{number}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(annotation_to_json(Annotation(volume, number, project.language, "abc",
                                                  segments)), encoding="utf-8")  # fmt: skip


def fake_lines(project, media_item, *, for_volume):
    assert media_source.admitted(project, media_item, for_volume)
    line = media_source.Line
    texts = [HIDDEN] * len(SAID) if media_item.code == "e02" else SAID
    return [line(100.0 + 10 * n, 104.0 + 10 * n, ("Ann",), t, "dub_text")
            for n, t in enumerate(texts)] + [
        line(100.0, 104.0, ("Ann",), "Words of another version", "speakers")]  # fmt: skip


def work(tmp_path, monkeypatch, *, said=None):
    project = media_project(tmp_path, read_up_to="vol01")
    add_source(project, codes=("e01", "e02"), volumes=("vol01", "vol02"))
    add_source(project, name="serie-other", codes=("e01",), volumes=("vol01",), language="fr")
    write_settings(project)
    chapter(project)
    cue = {"start": 98.0, "end": 150.0, "track": "t0001", "track_offset": 20.0, "votes": 9,
           "pass": "strict", "band": "rest"}  # fmt: skip
    for source, code in (("serie-s1", "e01"), ("serie-s1", "e02"), ("serie-other", "e01")):
        write_cues(project, source, code, [cue])
    monkeypatch.setattr(media_source, "lines", said or fake_lines)
    return project


def test_similarity_is_the_share_of_the_words_of_the_first_text():
    assert similarity("A frozen harbour!", "the FROZEN lake") == 0.5  # "a": too short
    assert similarity("The frozen port", "the port", stop=frozenset({"the"})) == 0.5
    assert similarity("", "anything") == 0.0


def test_spoken_text_prefers_the_dub_text_then_the_timed_words(tmp_path, monkeypatch):
    project = work(tmp_path, monkeypatch)
    (media_item,) = [e for e in media_source.media_items(project, "serie-s1") if e.code == "e01"]
    assert [t for _, _, t in spoken_text(project, media_item, for_volume="vol01")] == SAID
    speakers = [media_source.Line(1.0, 2.0, ("Ann",), "Another version", "speakers")]
    monkeypatch.setattr(media_source, "lines", lambda *a, **k: speakers)
    word = media_source.Word
    heard = [word("Hold", 1.0, 1.2), word("on.", 1.3, 1.5), word("Run", 1.6, 1.8),
             word("now", 3.5, 3.8)]  # fmt: skip
    monkeypatch.setattr(media_source, "words", lambda *a, **k: heard)
    assert spoken_text(project, media_item, for_volume="vol01") == [
        (1.0, 1.5, "Hold on."), (1.6, 1.8, "Run"), (3.5, 3.8, "now")]  # fmt: skip
    monkeypatch.setattr(media_source, "words", lambda *a, **k: [])
    assert spoken_text(project, media_item, for_volume="vol01") == []


def test_a_use_is_linked_to_its_segments_with_proposed_anchors(tmp_path, monkeypatch):
    project = work(tmp_path, monkeypatch)
    assert link(project, "vol01") == 1  # e02 not admitted, serie-other in another language
    (scene,) = load_scenes(project)
    assert (scene["source"], scene["media_item"], scene["chapter"]) == ("serie-s1", "e01", "03")
    assert (scene["from_segment"], scene["to_segment"]) == ("0042", "0050")
    assert scene["confidence"] >= LINK_MIN
    first = scene["anchors"][0]
    assert first["segment"] == "0042" and first["track_s"] == 22.0  # 20 + (100 - 98)
    assert HIDDEN not in scenes_path(project).read_text(encoding="utf-8")


def test_relinking_doubles_nothing_and_keeps_others_and_the_owners(tmp_path, monkeypatch):
    project = work(tmp_path, monkeypatch)
    other = {"source": "serie-s1", "media_item": "e09", "start": 1.0, "volume": "vol05"}
    owned = {**other, "volume": "vol01", "start": 98.0, "media_item": "e01", "track": "t0001",
             "keep": True}  # fmt: skip
    scenes_path(project).parent.mkdir(parents=True, exist_ok=True)
    scenes_path(project).write_text(json.dumps({"format": 1, "scenes": [other, owned]}), "utf-8")
    assert link(project, "vol01") == 0  # the owner's entry stands for that scene
    link(project, "vol01")
    assert load_scenes(project) == [owned, other]


def test_nothing_is_linked_under_link_min(tmp_path, monkeypatch):
    def unlike(project, media_item, *, for_volume):
        return [media_source.Line(100.0, 104.0, ("Ann",), "Lantern pickles marmalade "
                                  "trombone saxophone clarinet", "dub_text")]  # fmt: skip

    project = work(tmp_path, monkeypatch, said=unlike)
    assert link(project, "vol01") == 0
    assert load_scenes(project) == []


def owners_scene(project, **fields):
    """The owner's table holds one scene of the use of e01 (98-150, t0001), with other times."""
    entry = {"source": "serie-s1", "media_item": "e01", "start": 140.0, "end": 170.0,
             "track": "t0001", "volume": "vol01", "keep": True, **fields}  # fmt: skip
    scenes_path(project).parent.mkdir(parents=True, exist_ok=True)
    scenes_path(project).write_text(json.dumps({"format": 1, "scenes": [entry]}), "utf-8")
    return entry


def copies(project, **same_as):
    write_tracks(project, ("t0001", 10.0, None), ("t0002", 10.0, None))
    path = paths.library_path(project)
    data = json.loads(path.read_text(encoding="utf-8"))
    for track in data["tracks"]:
        if track["id"] in same_as:
            track["same_as"] = same_as[track["id"]]
    path.write_text(json.dumps(data), encoding="utf-8")


@pytest.mark.parametrize("volume", ["vol01", "vol05"])
def test_an_owners_scene_overlapping_a_use_stands_for_it(tmp_path, monkeypatch, volume):
    project = work(tmp_path, monkeypatch)
    assert link(project, "vol01") == 1  # a proposal, then the owner's table is imported
    (proposal,) = load_scenes(project)
    entry = owners_scene(project, volume=volume)
    scenes_path(project).write_text(json.dumps({"format": 1, "scenes": [proposal, entry]}), "utf-8")
    assert link(project, "vol01") == 0
    assert load_scenes(project) == [entry]


@pytest.mark.parametrize("linked", [{"t0002": "t0001"}, {"t0001": "t0002"}])
def test_an_owners_scene_of_another_copy_of_the_recording_stands_for_it(
    tmp_path, monkeypatch, linked
):
    project = work(tmp_path, monkeypatch)
    copies(project, **linked)
    owners_scene(project, track="t0002")
    assert link(project, "vol01") == 0


@pytest.mark.parametrize(
    "fields",
    [
        {"track": "t0002"},  # another recording
        {"track": "t0009"},  # a track the catalogue does not know
        {"start": 150.0},  # no overlap
        {"start": 10.0, "end": 98.0},
        {"end": None},
        {"track": None},
        {"media_item": "e02"},
        {"source": "serie-other"},
    ],
)
def test_a_use_an_owners_scene_does_not_cover_is_proposed(tmp_path, monkeypatch, fields):
    project = work(tmp_path, monkeypatch)
    copies(project)
    entry = owners_scene(project, **fields)
    if None in fields.values():  # the owner's entry lacks the field
        entry = {k: v for k, v in entry.items() if v is not None}
        scenes_path(project).write_text(json.dumps({"format": 1, "scenes": [entry]}), "utf-8")
    assert link(project, "vol01") == 1
    assert entry in load_scenes(project)


def saying(text):
    def lines(project, media_item, *, for_volume):
        return [media_source.Line(100.0, 104.0, ("Ann",), text, "dub_text")] if text else []

    return lines


FIVE = "Lantern burning frozen harbour boats. Boats, lantern!"


@pytest.mark.parametrize("text", [FIVE, ""])
def test_a_use_with_under_six_words_said_is_not_linked_and_counted(tmp_path, monkeypatch, text):
    project = work(tmp_path, monkeypatch, said=saying(text))
    told: list[str] = []
    assert link(project, "vol01", out=told.append) == 0
    assert load_scenes(project) == []
    assert told == ["1 use(s) of a source not linked: under 6 words said around them"]
    owners_scene(project)  # a covered use is not counted
    told.clear()
    link(project, "vol01", out=told.append)
    assert told == []


def test_a_use_with_six_words_said_is_linked(tmp_path, monkeypatch):
    project = work(tmp_path, monkeypatch, said=saying(FIVE + " Waited."))
    told: list[str] = []
    assert link(project, "vol01", out=told.append) == 1
    assert told == []


def test_brief_prints_the_uses_left_out(tmp_path, monkeypatch, capsys):
    project = work(tmp_path, monkeypatch, said=saying(FIVE))
    monkeypatch.setattr(media_source, "available", lambda project: True)
    report = brief.BriefReport(project.root / "build", ["03"], 0, [])
    monkeypatch.setattr(brief, "write_brief", lambda *a: report)
    assert cli.main(["music", "brief", "vol01", "--project", str(project.root)]) == 0
    out = capsys.readouterr().out
    assert "1 use(s) of a source not linked: under 6 words said" in out
    assert "Lantern" not in out


def test_link_writes_under_the_music_lock(project, monkeypatch):
    from fullcast.music import lock, scenes
    from fullcast.music.paths import MusicError

    taken = []
    real = lock.music_lock

    def watched(project, **kwargs):
        taken.append(True)
        return real(project, **kwargs)

    monkeypatch.setattr(lock, "music_lock", watched)
    try:
        scenes.link(project, "vol01")
    except MusicError:
        pass  # a project without music/ is refused by the lock itself
    assert taken
