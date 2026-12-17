"""Builders for plan tests: an invented English work with three voices and fake references."""

from __future__ import annotations

import json
from pathlib import Path

from cast_builder import write_ref
from fullcast.annotation.model import Annotation, Segment, annotation_to_json
from fullcast.project import Project, write_new_project

VOICES = {
    "narrator": {
        "refs": {"calm": "voices/narrator/calm.wav", "tension": "voices/narrator/tense.wav"},
        "approved": True,
    },
    "Ilse": {
        "refs": {
            "calm": "voices/ilse/calm.wav",
            "anger": "voices/ilse/anger.wav",
            "joy": "voices/ilse/joy.wav",
            "tension": "voices/ilse/tense.wav",
            "fear": "voices/ilse/fear.wav",
            "grave": "voices/ilse/grave.wav",
            "register:shout": "voices/ilse/shout.wav",
            "register:incantation": "voices/ilse/spell.wav",
        },
        "approved": True,
    },
    "Brann": {"refs": {"calm": "voices/brann/calm.wav", "anger": "voices/brann/anger.wav"}},
}
CHARACTERS = {
    "characters": [
        {"name": "Ilse", "main": True, "voices": "Ilse"},
        {"name": "Brann", "voices": "Brann"},
    ]
}


def english_work(tmp_path: Path, *, read_up_to: str | None = None, voices=None) -> Project:
    root = tmp_path / "work"
    write_new_project(root, title="Orchard", language="en")
    if read_up_to:
        config = root / "project.toml"
        text = config.read_text(encoding="utf-8")
        config.write_text(
            text.replace('# read_up_to = "vol03"', f'read_up_to = "{read_up_to}"'), "utf-8"
        )
    voices = voices or VOICES
    (root / "cast.json").write_text(json.dumps({"voices": voices}), encoding="utf-8")
    (root / "characters.json").write_text(json.dumps(CHARACTERS), encoding="utf-8")
    for entry in voices.values():
        for relative in entry.get("refs", {}).values():
            write_ref(root, relative, transcript=f"Words of {relative}.")
    return Project.load(root)


def narr(ident: str, para: int, text: str, **fields) -> Segment:
    fields.setdefault("voice", "narrator")
    fields.setdefault("family", "calm")
    return Segment(ident, para, "narr", text, **fields)


def tag(ident: str, para: int, text: str, **fields) -> Segment:
    return narr(ident, para, text, dialogue_tag=True, **fields)


def quote(ident: str, para: int, text: str, voice: str = "Ilse", **fields) -> Segment:
    fields.setdefault("family", "calm")
    return Segment(ident, para, "quote", text, voice=voice, **fields)


def write_chapter(project: Project, *segments: Segment, volume="vol01", chapter="01") -> None:
    annotation = Annotation(volume, chapter, project.language, "abc", tuple(segments))
    path = project.annotations_dir / volume / f"{chapter}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(annotation_to_json(annotation), encoding="utf-8")


def unmerged(project: Project, *chapters: str) -> Project:
    """The project with ``chapters`` of every volume read line by line (no merging)."""
    config = project.config_path
    listed = ", ".join(f'"{c}"' for c in chapters)
    text = config.read_text(encoding="utf-8").replace(
        "[engine]\n", f"[engine]\nunmerged_chapters = [{listed}]\n", 1
    )
    config.write_text(text, encoding="utf-8")
    return Project.load(project.root)


def plan_of(project: Project, *segments: Segment, chapter: str = "01"):
    from fullcast.engine.plan import build_plan

    write_chapter(project, *segments, chapter=chapter)
    return build_plan(project, "vol01", chapter)
