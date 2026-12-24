"""Annotation data: segments, drafts, final annotations, and their JSON form.

A chapter text is a list of paragraphs separated by one blank line. Each segment is an exact
slice of one paragraph; the segments of a paragraph, joined, give the paragraph back, so the
whole chapter can always be rebuilt from its segments (``join_segments``).
"""

from __future__ import annotations

import dataclasses
import hashlib
import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from fullcast import filememo
from fullcast.spoilers import FullcastError

FAMILIES = (
    "calm",
    "joy",
    "tenderness",
    "sadness",
    "worry",
    "fear",
    "anger",
    "surprise",
    "solemn",
    "tension",
)
# How a segment is delivered. narration and dialogue are the defaults of the two kinds.
REGISTERS = ("narration", "dialogue", "thought", "incantation", "reading", "shout", "whisper")
# narr: read by the narration voice; quote: a line spoken by someone; silent: a quote with
# nothing to say ("…"), not read; break: a scene break.
KINDS = ("narr", "quote", "silent", "break")
ID_RE = re.compile(r"\d{4,}[a-z]*")
NARRATOR = "narrator"
SCENE_BREAK = "***"
FORMAT_VERSION = 1


class AnnotationError(FullcastError):
    """A malformed text or annotation file. Story text only ever goes in ``details``."""

    def __init__(
        self,
        message: str,
        /,
        details: Any = None,
        *,
        volume: str | None = None,
        project: Any = None,
        **params: Any,
    ) -> None:
        if not params:  # a fixed message: braces in it are literal
            message = message.replace("{", "{{").replace("}", "}}")
        super().__init__(message, details, volume=volume, project=project, **params)


@dataclass(frozen=True)
class Segment:
    """One piece of a paragraph, read by one voice with one emotion.

    ``text`` is the exact slice of the paragraph, quote marks, dialogue dash and the spaces
    that follow it included (see ``spoken_text`` for the words alone). Fields after ``text``
    are decisions; they are empty in a draft.
    """

    id: str
    para: int
    kind: str
    text: str
    dialogue_tag: bool = False
    voice: str | None = None
    family: str | None = None
    nuance: str = ""
    intensity: int = 1
    register: str | None = None
    scene: bool = False
    pause_before: float | None = None
    ref: str | None = None
    pronounce: tuple[tuple[str, str], ...] = ()
    ignore: bool = False
    pov: str | None = None
    uncertain: bool = False

    @property
    def listing_kind(self) -> str:
        """Kind as shown to the annotator: ``tag`` is a narration segment marked dialogue tag."""
        return "tag" if self.kind == "narr" and self.dialogue_tag else self.kind


@dataclass(frozen=True)
class Edit:
    """A change applied from an accepted review row; ``start`` locates a text change."""

    key: str
    id: str
    field: str
    before: str
    after: str
    reason: str = ""
    start: int | None = None


@dataclass(frozen=True)
class Draft:
    """A chapter cut into numbered segments, before any decision."""

    volume: str
    chapter: str
    language: str
    source_sha256: str
    rules: int
    segments: tuple[Segment, ...]

    @property
    def digest(self) -> str:
        """Identifies the cutting: same source text and same cutting rules, same ids."""
        return hashlib.sha256(
            f"{self.language}:{self.rules}:{self.source_sha256}".encode()
        ).hexdigest()[:12]


@dataclass(frozen=True)
class Annotation:
    """The final annotation of a chapter (``annotations/<vol>/CC.json``)."""

    volume: str
    chapter: str
    language: str
    draft: str
    segments: tuple[Segment, ...]
    edits: tuple[Edit, ...] = ()
    # decisions refused while applying with ``partial=True`` (measurements only); not saved
    refused: tuple[Any, ...] = field(default=(), compare=False)


# -- source text ---------------------------------------------------------------------------


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def canonical_problems(text: str) -> list[int]:
    """Line numbers (1-based) where ``text`` departs from the chapter text format.

    Format: UTF-8, one paragraph per line, exactly one blank line between paragraphs, no
    space at either end of a line, no tab, one final newline.
    """
    bad: list[int] = []
    if not text.endswith("\n"):
        bad.append(text.count("\n") + 1)
    elif text.endswith("\n\n"):
        bad.append(text.count("\n"))
    lines = text[:-1].split("\n") if text.endswith("\n") else text.split("\n")
    for number, line in enumerate(lines, start=1):
        blank_expected = number % 2 == 0
        if blank_expected and line != "":
            bad.append(number)
        elif not blank_expected and (not line or line != line.strip() or "\t" in line):
            bad.append(number)
    return sorted(set(bad))


def paragraphs(text: str) -> list[str]:
    """Split a chapter text into paragraphs; refuse a text that is not in the format."""
    bad = canonical_problems(text)
    if bad:
        shown = ", ".join(str(n) for n in bad[:10])
        raise AnnotationError(
            "the chapter text is not in the expected format at {count} line(s) "
            f"(first lines: {shown}): one paragraph per line, one blank line between "
            "paragraphs, no tab, no space at either end of a line, one final newline",
            count=len(bad),
        )
    return text[:-1].split("\n\n")


def join_segments(segments: tuple[Segment, ...] | list[Segment]) -> str:
    """Rebuild the chapter text from its segments (the inverse of the draft)."""
    pieces: list[str] = []
    current = -1
    for segment in segments:
        if segment.para != current:
            if current >= 0:
                pieces.append("\n\n")
            current = segment.para
        pieces.append(segment.text)
    return "".join(pieces) + "\n"


def strip_marks(text: str, opening: str, closing: str) -> str:
    """Words of a segment without spaces, a leading dialogue dash or the outer quote marks."""
    words = text.strip()
    for dash in ("—", "―", "--", "– ", "- "):
        if words.startswith(dash):
            words = words[len(dash) :].lstrip()
            break
    if words[:1] and (words[0] in opening or words[0] == '"'):
        words = words[1:]
    if words[-1:] and (words[-1] in closing or words[-1] == '"'):
        words = words[:-1]
    return words.strip()


# -- JSON ------------------------------------------------------------------------------------

_SEGMENT_DEFAULTS = {f.name: f.default for f in dataclasses.fields(Segment) if f.name != "id"}
_ALWAYS = ("id", "para", "kind", "text")


def segment_to_json(segment: Segment) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for f in dataclasses.fields(Segment):
        value = getattr(segment, f.name)
        if f.name in _ALWAYS or value != f.default:
            out[f.name] = [list(p) for p in value] if f.name == "pronounce" else value
    return out


def segment_from_json(data: Any, where: str) -> Segment:
    if not isinstance(data, dict):
        raise AnnotationError(f"{where}: expected an object")
    unknown = set(data) - set(_SEGMENT_DEFAULTS) - {"id"}
    if unknown or any(key not in data for key in _ALWAYS):
        raise AnnotationError(f"{where}: unexpected or missing keys")
    values = dict(data)
    if not isinstance(values["id"], str) or not ID_RE.fullmatch(values["id"]):
        raise AnnotationError(f"{where}: malformed id")
    pronounce = values.get("pronounce", ())
    try:
        values["pronounce"] = tuple((str(a), str(b)) for a, b in pronounce)
        segment = Segment(**values)
    except (TypeError, ValueError):
        raise AnnotationError(f"{where}: malformed segment") from None
    if segment.kind == "silent" and has_words(segment.text):
        raise AnnotationError(f"{where}: a silent segment holds words, which would never be read")
    return segment


def has_words(text: str) -> bool:
    """Whether ``text`` holds something to say (a letter or a digit)."""
    return any(c.isalnum() for c in text)


def annotation_to_json(annotation: Annotation) -> str:
    """One segment per line, so that a change shows as a one-line diff."""
    head = {
        "format": FORMAT_VERSION,
        "volume": annotation.volume,
        "chapter": annotation.chapter,
        "language": annotation.language,
        "draft": annotation.draft,
    }
    lines = ["{"]
    lines += [f"  {json.dumps(k)}: {json.dumps(v, ensure_ascii=False)}," for k, v in head.items()]
    segments = [json.dumps(segment_to_json(s), ensure_ascii=False) for s in annotation.segments]
    lines.append('  "segments": [')
    lines.append(",\n".join(f"    {s}" for s in segments))
    lines.append("  ],")
    edits = [
        json.dumps(
            {k: v for k, v in dataclasses.asdict(e).items() if v is not None}, ensure_ascii=False
        )
        for e in annotation.edits
    ]
    lines.append('  "edits": [' + ("" if edits else "]"))
    if edits:
        lines.append(",\n".join(f"    {e}" for e in edits))
        lines.append("  ]")
    lines.append("}")
    return "\n".join(lines) + "\n"


def annotation_from_json(text: str, where: str = "annotation") -> Annotation:
    try:
        data = json.loads(text)
    except json.JSONDecodeError as error:  # line and column only: no text of the file
        raise AnnotationError(
            f"{where}: not valid JSON at line {error.lineno}, column {error.colno}"
        ) from None
    if not isinstance(data, dict) or data.get("format") != FORMAT_VERSION:
        raise AnnotationError(f"{where}: not a fullcast annotation (format {FORMAT_VERSION})")
    try:
        segments = tuple(
            segment_from_json(s, f"{where} segment {n}") for n, s in enumerate(data["segments"])
        )
        edits = tuple(Edit(**e) for e in data.get("edits", []))
        if any(not ID_RE.fullmatch(str(e.id)) for e in edits):
            raise AnnotationError(f"{where}: malformed id in edits")
        return Annotation(
            volume=str(data["volume"]),
            chapter=str(data["chapter"]),
            language=str(data["language"]),
            draft=str(data["draft"]),
            segments=segments,
            edits=edits,
        )
    except (KeyError, TypeError):
        raise AnnotationError(f"{where}: missing or malformed fields") from None


def load_annotation(path: Path) -> Annotation:
    if not path.is_file():
        raise AnnotationError("annotation not found: {path}", path=path)
    return filememo.read(
        "annotation",
        path,
        lambda: annotation_from_json(path.read_text(encoding="utf-8"), path.name),
    )
