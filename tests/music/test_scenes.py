"""Scenes of a video source linked to the text of the book: ``music/scenes.json``."""

from __future__ import annotations

import json

from fullcast.annotation.model import Annotation, Segment, annotation_to_json
from fullcast.music import media_source
from fullcast.music.recognize import write_cues
from fullcast.music.scenes import LINK_MIN, link, load_scenes, scenes_path, similarity, spoken_text
from media_builder import add_source, media_project
from music_builder import write_settings

HIDDEN = "Quillmarrow"  # said in e02, an episode of vol02 (past the boundary)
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


def fake_lines(project, episode, *, for_volume):
    assert media_source.admitted(project, episode, for_volume)
    line = media_source.Line
    texts = [HIDDEN] * len(SAID) if episode.code == "e02" else SAID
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
    (episode,) = [e for e in media_source.episodes(project, "serie-s1") if e.code == "e01"]
    assert [t for _, _, t in spoken_text(project, episode, for_volume="vol01")] == SAID
    speakers = [media_source.Line(1.0, 2.0, ("Ann",), "Another version", "speakers")]
    monkeypatch.setattr(media_source, "lines", lambda *a, **k: speakers)
    word = media_source.Word
    heard = [word("Hold", 1.0, 1.2), word("on.", 1.3, 1.5), word("Run", 1.6, 1.8),
             word("now", 3.5, 3.8)]  # fmt: skip
    monkeypatch.setattr(media_source, "words", lambda *a, **k: heard)
    assert spoken_text(project, episode, for_volume="vol01") == [
        (1.0, 1.5, "Hold on."), (1.6, 1.8, "Run"), (3.5, 3.8, "now")]  # fmt: skip
    monkeypatch.setattr(media_source, "words", lambda *a, **k: [])
    assert spoken_text(project, episode, for_volume="vol01") == []


def test_a_use_is_linked_to_its_segments_with_proposed_anchors(tmp_path, monkeypatch):
    project = work(tmp_path, monkeypatch)
    assert link(project, "vol01") == 1  # e02 not admitted, serie-other in another language
    (scene,) = load_scenes(project)
    assert (scene["source"], scene["episode"], scene["chapter"]) == ("serie-s1", "e01", "03")
    assert (scene["from_segment"], scene["to_segment"]) == ("0042", "0050")
    assert scene["confidence"] >= LINK_MIN
    first = scene["anchors"][0]
    assert first["segment"] == "0042" and first["track_s"] == 22.0  # 20 + (100 - 98)
    assert HIDDEN not in scenes_path(project).read_text(encoding="utf-8")


def test_relinking_doubles_nothing_and_keeps_others_and_the_owners(tmp_path, monkeypatch):
    project = work(tmp_path, monkeypatch)
    other = {"source": "serie-s1", "episode": "e09", "start": 1.0, "volume": "vol05"}
    owned = {**other, "volume": "vol01", "start": 98.0, "episode": "e01", "track": "t0001",
             "keep": True}  # fmt: skip
    scenes_path(project).parent.mkdir(parents=True, exist_ok=True)
    scenes_path(project).write_text(json.dumps({"format": 1, "scenes": [other, owned]}), "utf-8")
    assert link(project, "vol01") == 0  # the owner's entry stands for that scene
    link(project, "vol01")
    assert load_scenes(project) == [owned, other]


def test_nothing_is_linked_under_link_min(tmp_path, monkeypatch):
    def unlike(project, episode, *, for_volume):
        return [media_source.Line(100.0, 104.0, ("Ann",), "Lantern pickles marmalade "
                                  "trombone saxophone", "dub_text")]  # fmt: skip

    project = work(tmp_path, monkeypatch, said=unlike)
    assert link(project, "vol01") == 0
    assert load_scenes(project) == []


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
