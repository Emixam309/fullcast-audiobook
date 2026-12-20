"""Cut a chapter into numbered segments at quotation marks, dialogue dashes and paragraphs.

The draft only marks what it can tell from punctuation: a quote, and a dialogue tag right
after a quote or inside one. It never guesses a speaker. Each segment is a slice of its
paragraph; a cut never drops or adds a character (``join_segments`` gives the text back).

Spaces at a cut end the segment before it: every segment but the first of a paragraph starts
with a character that is not a space.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from fullcast.annotation.model import (
    SCENE_BREAK,
    AnnotationError,
    Draft,
    Segment,
    paragraphs,
    sha256_text,
)
from fullcast.languages import Language, get_language
from fullcast.project import ConfigError, Project

# Version of the cutting rules. Change it whenever a change to this module can move a cut:
# decisions written for one version are refused by another.
DRAFT_RULES = 3
# Longest dialogue tag, in words (characters for scripts without spaces).
MAX_TAG_TOKENS = 8

_DIALOGUE_DASH = re.compile(r"(?:[—―]+|-{2,})\s*|[–-]\s+")
# Languages whose books open a line of dialogue with a dash. Elsewhere a leading dash is a
# list item or a pause, not speech.
DASH_DIALOGUE = frozenset({"fr", "es", "pt", "it", "ru", "pl", "el", "sv", "fi", "da", "no", "tr"})
_RUSSIAN_STYLE = frozenset({"ru", "pl"})
_RUSSIAN_TOGGLE = re.compile(r"(?<=[,.!?…])\s+[—―]\s")
_INCISE_OPEN = re.compile(r"\s[—―](?=[^\W\d_])")
_INCISE_CLOSE = re.compile(r"(?<=\w)[—―][,.;:!?…]*\s*")
_TAG_END = re.compile(r"[,.;:!?…。、！？]+[\"'”’»」』)）]*(?:\s+|$)")
_TAG_STARTERS = {"ja": ("と", "って")}


@dataclass
class _Piece:
    kind: str  # narr or quote
    start: int
    end: int
    tag: bool = False


def _quote_spans(
    text: str, language: Language, continuing: bool
) -> tuple[list[tuple[int, int]], bool]:
    """Top-level quotes of a paragraph, and whether the paragraph ends inside one.

    ``continuing``: the previous paragraph ended inside a quote. A closing mark at the very
    start then opens the continued quote (French books mark continued quotes with »).
    """
    openers = set(language.quote_open)
    closers = set(language.quote_close)
    toggles = set(language.quote_toggle) | {'"'}
    stack: list[str] = []
    spans: list[tuple[int, int]] = []
    start = 0
    for index, char in enumerate(text):
        if char in toggles:
            if stack and stack[-1] == char:
                stack.pop()
                if not stack:
                    spans.append((start, index + 1))
                continue
            opening = True
        elif char in openers:
            opening = True
        elif char in closers:
            if stack:
                stack.pop()
                if not stack:
                    spans.append((start, index + 1))
            elif index == 0 and continuing:
                stack.append(char)
                start = 0
            continue
        else:
            continue
        if opening:
            if not stack:
                start = index
            stack.append(char)
    if stack:
        spans.append((start, len(text)))
    return spans, bool(stack)


def _speech_tags(text: str, start: int, end: int, language: Language) -> list[tuple[int, int]]:
    """Dialogue tags set inside a quote, as (start, end) slices of ``text``."""
    inner = text[start:end]
    found: list[tuple[int, int]] = []
    own = language.quote_tags(inner)
    if own is not None:  # the language finds its own tags (French)
        found = [(start + a, start + b) for a, b in own]
    elif language.incise_dashes:
        position = 0
        while True:
            opening = _INCISE_OPEN.search(inner, position)
            if not opening:
                break
            closing = _INCISE_CLOSE.search(inner, opening.end())
            stop = closing.end() if closing else len(inner)
            found.append((start + opening.start() + 1, start + stop))
            position = stop
    elif language.code in _RUSSIAN_STYLE:
        marks = [m.start() for m in _RUSSIAN_TOGGLE.finditer(inner)]
        for index in range(0, len(marks), 2):
            tag_start = marks[index]
            tag_end = marks[index + 1] if index + 1 < len(marks) else len(inner)
            while tag_start < len(inner) and inner[tag_start].isspace():
                tag_start += 1
            found.append((start + tag_start, start + tag_end))
    # a tag reaching the end of the quote takes the closing marks with it
    return [(a, b) for a, b in found if b > a]


def _is_tag_start(piece: str, quote: str, language: Language) -> bool:
    words = piece.lstrip()
    if not words or words.startswith(("(", "（")):
        return False
    if words[0] == "," or words[0].islower():
        return True
    inner = quote.rstrip().rstrip("".join(language.quote_close) + '"').rstrip()
    if inner.endswith(","):
        return True  # "Hello," said Alden.
    return words.startswith(_TAG_STARTERS.get(language.code, ()))


def _tag_after_quote(text: str, piece: _Piece, language: Language) -> int | None:
    """End of the dialogue tag that opens a narration piece, if it is short enough."""
    body = text[piece.start : piece.end]
    lead = len(body) - len(body.lstrip(" ,"))
    match = _TAG_END.search(body, lead)
    end = match.end() if match else len(body)
    if len(language.tokens(body[:end])) > MAX_TAG_TOKENS or not language.tokens(body[:end]):
        return None
    return piece.start + end


def _cut_paragraph(text: str, language: Language, continuing: bool) -> tuple[list[_Piece], bool]:
    spans, open_at_end = _quote_spans(text, language, continuing)
    dashes = language.code in DASH_DIALOGUE
    if dashes and (not spans or spans[0][0] != 0) and _DIALOGUE_DASH.match(text):
        spans, open_at_end = [(0, len(text))], False
    pieces: list[_Piece] = []
    position = 0
    for start, end in spans:
        if start > position:
            pieces.append(_Piece("narr", position, start))
        cursor = start
        for tag_start, tag_end in _speech_tags(text, start, end, language):
            if tag_start > cursor:
                pieces.append(_Piece("quote", cursor, tag_start))
            pieces.append(_Piece("narr", tag_start, tag_end, tag=True))
            cursor = tag_end
        if end > cursor:
            pieces.append(_Piece("quote", cursor, end))
        position = end
    if position < len(text):
        pieces.append(_Piece("narr", position, len(text)))
    pieces = _split_tags_after_quotes(text, pieces, language)
    return _tidy(text, pieces, language.quote_open), open_at_end


def _split_tags_after_quotes(text: str, pieces: list[_Piece], language: Language) -> list[_Piece]:
    out: list[_Piece] = []
    for index, piece in enumerate(pieces):
        previous = pieces[index - 1] if index else None
        if (
            piece.kind == "narr"
            and not piece.tag
            and previous is not None
            and previous.kind == "quote"
            and _is_tag_start(
                text[piece.start : piece.end], text[previous.start : previous.end], language
            )
        ):
            end = _tag_after_quote(text, piece, language)
            if end is not None:
                out.append(_Piece("narr", piece.start, end, tag=True))
                if end < piece.end:
                    out.append(_Piece("narr", end, piece.end))
                continue
        out.append(piece)
    return out


def _joins_neighbour(piece: str, kind: str, openers: str) -> bool:
    """Narration without a letter or digit, or the closing marks left after a tag."""
    if any(c.isalnum() for c in piece):
        return False
    first = piece.lstrip()[:1]
    return kind == "narr" or not (first in openers or first in '"—―-–')


def _tidy(text: str, pieces: list[_Piece], openers: str) -> list[_Piece]:
    """Spaces at a cut go to the piece before it; narration without a letter or digit joins
    a neighbour (``«Hi».`` stays one quote), and so do closing marks left after a tag."""
    for index in range(1, len(pieces)):
        piece = pieces[index]
        while piece.start < piece.end and text[piece.start].isspace():
            piece.start += 1
            pieces[index - 1].end += 1
    pieces = [p for p in pieces if p.end > p.start]
    tidy: list[_Piece] = []
    pending_start: int | None = None
    for piece in pieces:
        if _joins_neighbour(text[piece.start : piece.end], piece.kind, openers) and len(pieces) > 1:
            if tidy:
                tidy[-1].end = piece.end
            elif pending_start is None:
                pending_start = piece.start
            continue
        if pending_start is not None:
            piece.start = pending_start
            pending_start = None
        tidy.append(piece)
    if pending_start is not None:  # only wordless narration around nothing: keep it whole
        tidy.append(_Piece("narr", pending_start, len(text)))
    return tidy


def id_width(count: int) -> int:
    return max(4, len(str(count)))


def draft_text(text: str, language: Language, volume: str, chapter: str) -> Draft:
    """Cut a chapter text (in the chapter text format) into numbered segments."""
    raw: list[tuple[int, str, str, bool]] = []
    continuing = False
    for para, paragraph in enumerate(paragraphs(text)):
        if paragraph == SCENE_BREAK:
            raw.append((para, "break", paragraph, False))
            continuing = False
            continue
        pieces, continuing = _cut_paragraph(paragraph, language, continuing)
        for p in pieces:
            piece = paragraph[p.start : p.end]
            kind = p.kind
            if kind == "quote" and not any(c.isalnum() for c in piece):
                kind = "silent"  # nothing to say ("…"): no decision, not read
            raw.append((para, kind, piece, p.tag))
    width = id_width(len(raw))
    segments = tuple(
        Segment(id=str(n).zfill(width), para=para, kind=kind, text=piece, dialogue_tag=tag)
        for n, (para, kind, piece, tag) in enumerate(raw, start=1)
    )
    return Draft(
        volume=volume,
        chapter=chapter,
        language=language.code,
        source_sha256=sha256_text(text),
        rules=DRAFT_RULES,
        segments=segments,
    )


def render_listing(draft: Draft) -> str:
    """What the annotator reads: one line per segment, ``id<TAB>kind<TAB>text``.

    A blank line separates paragraphs. Text is shown without the spaces at its ends, which
    belong to the cutting, not to the decisions.
    """
    head = [
        f"# fullcast draft {draft.volume}/{draft.chapter}, language {draft.language}, "
        f"{len(draft.segments)} segments",
        "# Copy the next line, as is, at the top of the decisions file.",
        f"draft\t{draft.digest}",
        "# id\tkind\ttext  (kinds: narr, tag = dialogue tag, quote, silent = nothing to say, "
        "break = scene break)",
    ]
    lines: list[str] = []
    para = 0
    for segment in draft.segments:
        if segment.para != para:
            lines.append("")
            para = segment.para
        lines.append(f"{segment.id}\t{segment.listing_kind}\t{segment.text.strip()}")
    return "\n".join(head + lines) + "\n"


def chapter_name(project: Project, volume: str, chapter: str) -> str:
    """The file stem of a chapter: ``3`` and ``03`` both name ``text/<vol>/03.txt``."""
    project.volume_settings(volume)  # validates the volume name
    folder = project.text_dir / volume
    if not chapter.isdigit():
        raise ConfigError(f"invalid chapter {chapter!r}: expected a number such as 03")
    if folder.is_dir():
        for path in sorted(folder.glob("*.txt")):
            if path.stem.isdigit() and int(path.stem) == int(chapter):
                return path.stem
    raise AnnotationError(
        "no text for chapter {chapter} in {folder}; run fullcast import first",
        chapter=int(chapter),
        folder=folder,
    )


def draft_chapter(project: Project, volume: str, chapter: str) -> Draft:
    """Draft of ``text/<volume>/<chapter>.txt`` (``3`` and ``03`` name the same chapter)."""
    name = chapter_name(project, volume, chapter)
    text = (project.text_dir / volume / f"{name}.txt").read_text(encoding="utf-8")
    try:
        return draft_text(text, get_language(project.language), volume, name)
    except AnnotationError as error:
        error.project, error.volume = project, volume
        raise


def draft_for_language(text: str, code: str, volume: str = "vol01", chapter: str = "01") -> Draft:
    return draft_text(text, get_language(code), volume, chapter)
