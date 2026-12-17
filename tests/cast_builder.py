"""Builders for casting tests: invented voices, fake reference files, segments."""

import json
from pathlib import Path

from fullcast.annotation.model import Annotation, Segment


def write_ref(root: Path, relative: str, transcript: str | None = "Some words.") -> None:
    """A fake reference: a few bytes of audio and, unless None, its transcript next to it."""
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"RIFF fake audio")
    if transcript is not None:
        path.with_suffix(".txt").write_text(transcript, encoding="utf-8")


def setup_cast(project, voices, *, characters=None, volumes=None, nuances=None, refs=True):
    """Write cast.json (and characters.json, nuances.tsv when given); create every ref."""
    root = project.root
    cast = {"voices": voices}
    if volumes is not None:
        cast["volumes"] = volumes
    (root / "cast.json").write_text(json.dumps(cast), encoding="utf-8")
    if characters is not None:
        (root / "characters.json").write_text(json.dumps(characters), encoding="utf-8")
    if nuances is not None:
        (root / "nuances.tsv").write_text(nuances, encoding="utf-8")
    if refs:
        blocks = [*voices.values()]
        blocks += [v for vol in (volumes or {}).values() for v in vol.values()]
        for entry in blocks:
            for path in entry.get("refs", {}).values():
                write_ref(root, path)


def seg(ident="0001", voice="Ilse", family="calm", **fields) -> Segment:
    fields.setdefault("kind", "quote")
    fields.setdefault("text", '"Hello there," ')
    return Segment(id=ident, para=1, voice=voice, family=family, **fields)


def annotation(volume, chapter, *segments) -> Annotation:
    return Annotation(
        volume=volume, chapter=chapter, language="en", draft="abc", segments=tuple(segments)
    )


def write_annotation(project, volume, chapter, *segments) -> None:
    from fullcast.annotation.model import annotation_to_json

    path = project.annotations_dir / volume / f"{chapter}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(annotation_to_json(annotation(volume, chapter, *segments)), encoding="utf-8")
