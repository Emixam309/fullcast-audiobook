"""Builders for ``fullcast check`` tests: an invented French work whose files agree."""

import json
from pathlib import Path

from cast_builder import write_ref
from fullcast.annotation.model import Annotation, Segment, annotation_to_json, join_segments
from fullcast.project import Project, write_new_project

CHARACTERS = {
    "narrator": "Bastien",
    "characters": [
        {"name": "Bastien", "main": True, "voices": "Bastien"},
        {"name": "Odile", "aliases": ["Dame Odile"], "voices": "Odile"},
        {"name": "Hugues", "voices": "Hugues"},
    ],
}
VOICES = {
    "narrator": {"refs": {"calm": "voices/narrator/calm.wav"}, "approved": True},
    "Bastien": {"refs": {"calm": "voices/bastien/calm.wav"}, "approved": True},
    "Odile": {"refs": {"calm": "voices/odile/calm.wav"}},
    "Hugues": {"refs": {"calm": "voices/hugues/calm.wav"}},
}
LEXICON = "\\bOdile\\b\tO-dile\n\\bmaison\\b\tauberge\n"


def french_project(tmp_path: Path, *, language: str = "fr", read_up_to: str = "vol02") -> Project:
    root = tmp_path / "work"
    write_new_project(root, title="Oeuvre", language=language)
    config = root / "project.toml"
    text = config.read_text(encoding="utf-8")
    config.write_text(
        text.replace('# read_up_to = "vol03"', f'read_up_to = "{read_up_to}"'), "utf-8"
    )
    (root / "characters.json").write_text(json.dumps(CHARACTERS), encoding="utf-8")
    (root / "cast.json").write_text(json.dumps({"voices": VOICES}), encoding="utf-8")
    for entry in VOICES.values():
        for path in entry["refs"].values():
            write_ref(root, path)
    (root / "lexicon.tsv").write_text(LEXICON, encoding="utf-8")
    return Project.load(root)


class Chapter:
    """Paragraphs of segments; ``write`` saves the text and the matching annotation."""

    def __init__(self) -> None:
        self.segments: list[Segment] = []
        self.para = -1

    def _add(self, kind: str, text: str, voice: str, **fields) -> None:
        ident = f"{len(self.segments) + 1:04d}"
        self.segments.append(
            Segment(ident, self.para, kind, text, voice=voice, family="calm", **fields)
        )

    def narration(self, text: str, voice: str = "narrator", **fields) -> "Chapter":
        self.para += 1
        self._add("narr", text, voice, **fields)
        return self

    def line(self, voice: str, words: str, tag: str | None = None, **fields) -> "Chapter":
        self.para += 1
        self._add("quote", f"« {words} »" + (" " if tag else ""), voice, **fields)
        if tag:
            self._add("narr", tag, "narrator", dialogue_tag=True)
        return self

    def write(self, project: Project, volume: str, number: str) -> None:
        text = join_segments(self.segments)
        folder = project.text_dir / volume
        folder.mkdir(parents=True, exist_ok=True)
        (folder / f"{number}.txt").write_text(text, encoding="utf-8")
        annotation = Annotation(volume, number, "fr", "x", tuple(self.segments))
        path = project.annotations_dir / volume / f"{number}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(annotation_to_json(annotation), encoding="utf-8")


def clean_chapter(*extra: str) -> Chapter:
    """No finding at all: every check passes. ``extra``: narration paragraphs added after the
    heading (they renumber every segment)."""
    chapter = Chapter().narration("Chapitre un")
    for text in extra:
        chapter.narration(text)
    return (
        chapter.narration("Odile entra dans la salle.")
        .line("Odile", "Bonjour.", "dit-elle.")
        .line("Odile", "Je suis ravie.", "ajouta-t-elle.")
        .line("Odile", "Tout va bien.", "souffla-t-elle.")
        .line("Hugues", "Me voici.", "dit Hugues.")
        .line("Hugues", "Je suis arrivé.", "dit-il.")
        .line("Hugues", "Asseyez-vous.", "lança-t-il.")
        .line("Hugues", "Bien.", "conclut-il.")
        .line("Hugues", "Partons.", "reprit-il.")
        .line("Bastien", "Entrez.", "dis-je.")
        .line("Odile", "Merci, Dame Odile.", None)
    )
