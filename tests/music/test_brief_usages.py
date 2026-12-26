"""The digest of a volume shows the uses of its media items seen in a video source."""

from __future__ import annotations

import json

from fullcast.music import paths
from fullcast.music.brief import write_brief
from fullcast.music.scenes import scenes_path
from fullcast.music.settings import DEFAULT_SETTINGS
from fullcast.music.usage import usage_path
from music_builder import EVEN_IDS, write_annotation, write_settings, write_tracks

LATER = "Quillmarrow"  # the summary of a use in a later volume


def use(volume, summary, confidence="high"):
    return {"volume": volume, "source": "serie-s1", "media_item": "e01", "start": 12.0, "end": 40.0,
            "track_from": 5.0, "scene_kind": "fight", "mood": "tense", "intensity": "high",
            "fight": True, "who": ["Ann"], "summary": summary,
            "confidence": confidence}  # fmt: skip


def work(project, follow="key_scenes"):
    write_settings(project, DEFAULT_SETTINGS.replace('follow = "key_scenes"',
                                                     f'follow = "{follow}"'))  # fmt: skip
    write_tracks(project, ("t0001", 10.0, 480000))
    write_annotation(project, EVEN_IDS, "vol01", "07", text="Words said here.")
    path = usage_path(project, "t0001")
    path.parent.mkdir(parents=True, exist_ok=True)
    uses = [use("vol01", "A stand at the gate."), use("vol01", "A quiet walk.", "low"),
            use("vol02", LATER)]  # fmt: skip
    path.write_text(json.dumps({"format": 1, "track": "t0001", "uses": uses}), "utf-8")
    return project


def digest(project):
    return (paths.private_dir(project, "vol01") / "tracks.md").read_text(encoding="utf-8")


def test_the_digest_of_a_volume_shows_the_uses_of_its_media_items(project):
    work(project)
    before = {p for p in project.root.rglob("*") if p.is_file()}
    write_brief(project, "vol01")
    text = digest(project)
    assert "- seen in the source:" in text
    assert "vol01 serie-s1 e01 0:12.0-0:40.0" in text and "A stand at the gate." in text
    assert "A quiet walk." not in text  # key_scenes: high confidence only
    assert LATER not in text
    private = project.root / "build" / "private"
    made = {p for p in project.root.rglob("*") if p.is_file()} - before
    assert made and all(private in p.parents for p in made)


def scene(volume, source, confidence):
    return {"source": source, "media_item": "e01", "start": 12.0, "end": 40.0, "track": "t0001",
            "track_from": 5.0, "volume": volume, "chapter": "07", "from_segment": "0004",
            "to_segment": "0009", "confidence": confidence,
            "anchors": [{"track_s": 7.5, "segment": "0004", "score": 0.6}]}  # fmt: skip


def with_scenes(project):
    scenes = [scene("vol01", "serie-key", 0.9), scene("vol01", "serie-weak", 0.6),
              scene("vol02", LATER, 0.9)]  # fmt: skip
    scenes_path(project).write_text(json.dumps({"format": 1, "scenes": scenes}), "utf-8")


def test_the_digest_shows_the_volumes_scenes_with_proposed_anchors(project):
    with_scenes(work(project))
    write_brief(project, "vol01")
    text = digest(project)
    assert "proposed: a lead, never an order" in text
    assert "chapter 07, segments 0004-0009: serie-key e01 0:12.0-0:40.0" in text
    assert "7.5 s ~ segment 0004" in text
    assert "serie-weak" not in text  # key_scenes: likeness from KEY_MIN only
    assert LATER not in text
    with_scenes(work(project, "always"))
    write_brief(project, "vol01")
    assert "serie-weak" in digest(project) and LATER not in digest(project)
    with_scenes(work(project, "never"))
    write_brief(project, "vol01")
    assert "serie-key" not in digest(project)


def test_always_shows_every_use_and_never_none(project):
    work(project, "always")
    write_brief(project, "vol01")
    assert "A quiet walk." in digest(project) and LATER not in digest(project)
    paths.settings_path(project).write_text(
        DEFAULT_SETTINGS.replace('follow = "key_scenes"', 'follow = "never"'), "utf-8"
    )
    write_brief(project, "vol01")
    assert "seen in the source" not in digest(project)


def test_a_scene_kept_for_an_owner_field_alone_is_left_out_not_a_crash(project):
    work(project, "always")
    owner_only = {"volume": "vol01", "track": "t0001", "note": "keep this one"}
    scenes = [scene("vol01", "serie-key", 0.9), owner_only]
    scenes_path(project).write_text(json.dumps({"format": 1, "scenes": scenes}), "utf-8")
    write_brief(project, "vol01")
    assert "serie-key" in digest(project) and "keep this one" not in digest(project)
