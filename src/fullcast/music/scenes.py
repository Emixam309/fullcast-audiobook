"""Scenes of a video source linked to the text of the book: ``music/scenes.json``
(skills/reference/music.md).

Each use of a track in a media item (``recognize.usages``: strict, or tolerant and confirmed by
ear) is compared with the text of the volume by what is **said in the language of the book**
around it (``spoken_text``): the subtitle track that carries the dub's text when the source
has one, else the timed words heard on the dub. A track that only names the speakers is never
read for its text: that text may be another version's.

The link is a proposal, never a finding: the chapter and the paragraphs whose words the lines
share most, kept only from ``LINK_MIN`` of likeness (provisional, to be measured on a real
work), and only for a use around which ``WORDS_MIN`` distinct compared words or more are said:
on a handful of words the likeness is high by chance. Then, as the tool replaced did, each line
said from ``LEAD_S`` before the use to its end gets the paragraph that resembles it most within
the scene's paragraphs and ``ANCHOR_WINDOW`` around them, kept from ``ANCHOR_MIN``: an anchor
``{track_s, segment, score}``, the instant of the track played at that line and the first
segment of that paragraph.

No media item past the volume's boundary is linked, nor one in another language than the
project's. Linking again replaces the tool's own scenes of the volume; a scene of another
volume is never removed, and an entry holding a field the tool does not write (the owner's
scene) is kept as it is. The owner's scene, whatever its volume, stands for every use of its
source and media item that it overlaps in time, of its track or another copy of the recording:
no scene is proposed for such a use. No command prints the file and no route serves it: the
planner's digest, which cites it, is written under ``build/private/``.
"""

from __future__ import annotations

import json
import re
import statistics
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from fullcast.languages import get_language
from fullcast.music import media_source, paths
from fullcast.project import Project
from fullcast.spoilers import atomic_write_text

FORMAT = 1
LINK_MIN = 0.5  # provisional: to be measured on a real work
KEY_MIN = 0.75  # provisional: a scene this alike is a key scene for ``follow = "key_scenes"``
ANCHOR_MIN = 0.34  # a line's anchor is kept from this share of its words in the paragraph
# provisional: on one real media item, 11 of the 21 uses passing LINK_MIN were compared on 1 to 3
# words, and the chapters found were scattered over the volume
WORDS_MIN = 6
ANCHOR_WINDOW = 15  # paragraphs around the scene where a line's paragraph is searched
LEAD_S = 0.5  # lines starting this long before the use still belong to it
PHRASE_GAP_S = 1.0  # timed words: a silence this long ends a phrase
MIN_LETTERS = 3  # words of fewer letters are not compared
_ENDS = tuple(".!?…")
_WORD = re.compile(r"[^\W\d_]+")
_ORDER = ("source", "media_item", "start", "end", "track", "track_from", "volume", "chapter",
          "from_segment", "to_segment", "confidence", "anchors")  # fmt: skip
_TOOL_KEYS = frozenset(_ORDER)


@dataclass(frozen=True)
class _Paragraph:
    number: int
    ids: tuple[str, ...]
    text: str
    words: frozenset[str]


def scenes_path(project: Project) -> Path:
    return paths.music_dir(project) / "scenes.json"


def load_scenes(project: Project) -> list[dict]:
    """Every scene of the file, of all volumes; empty when there is none."""
    path = scenes_path(project)
    if not path.is_file():
        return []
    return list(json.loads(path.read_text(encoding="utf-8")).get("scenes", []))


def _words(text: str, stop: frozenset[str]) -> frozenset[str]:
    return frozenset(w for w in _WORD.findall(text.casefold())
                     if len(w) >= MIN_LETTERS and w not in stop)  # fmt: skip


def _share(mine: frozenset[str], other: frozenset[str]) -> float:
    return len(mine & other) / len(mine) if mine else 0.0


def similarity(a: str, b: str, *, stop: frozenset[str] = frozenset()) -> float:
    """The share of the words of ``a`` that ``b`` has too (case and punctuation left out,
    words of fewer than three letters and ``stop`` words too); 0 when ``a`` has none."""
    return _share(_words(a, stop), _words(b, stop))


def spoken_text(project: Project, media_item: media_source.MediaItem, *,
                for_volume: str) -> list[tuple[float, float, str]]:  # fmt: skip
    """What is said in the language of the book in ``media_item``: its ``dub_text`` lines, else
    its timed words gathered in phrases; nothing from a ``speakers`` track alone."""
    lines = media_source.lines(project, media_item, for_volume=for_volume)
    dub = [(x.start, x.end, x.text) for x in lines if x.role == "dub_text"]
    if dub:
        return dub
    found: list[tuple[float, float, str]] = []
    phrase: list[media_source.Word] = []

    def close() -> None:
        found.append((phrase[0].start, phrase[-1].end, " ".join(w.text for w in phrase)))
        phrase.clear()

    for word in media_source.words(project, media_item, for_volume=for_volume):
        if phrase and word.start - phrase[-1].end >= PHRASE_GAP_S:
            close()
        phrase.append(word)
        if word.text.rstrip().endswith(_ENDS):
            close()
    if phrase:
        close()
    return found


def _paragraphs(project: Project, volume: str, chapter: str,
                stop: frozenset[str]) -> list[_Paragraph]:  # fmt: skip
    from fullcast.engine.plan import chapter_annotation

    ids: dict[int, list[str]] = {}
    texts: dict[int, list[str]] = {}
    for segment in chapter_annotation(project, volume, chapter).segments:
        ids.setdefault(segment.para, []).append(segment.id)
        texts.setdefault(segment.para, []).append(segment.text)
    return [_Paragraph(p, tuple(ids[p]), " ".join(texts[p]), _words(" ".join(texts[p]), stop))
            for p in sorted(ids)]  # fmt: skip


def _best(words: frozenset[str], among: list[_Paragraph]) -> tuple[_Paragraph | None, float]:
    """The paragraph sharing most of ``words`` (the first one on a tie) and that share."""
    if not words or not among:
        return None, 0.0
    best = max(among, key=lambda p: _share(words, p.words))  # max keeps the first on a tie
    return best, _share(words, best.words)


def _scene(cue: dict, said: list[tuple[float, float, str]], chapter: str,
           paras: list[_Paragraph], stop: frozenset[str]) -> dict | None:  # fmt: skip
    """The scene of ``cue`` in ``chapter``, or None when no line finds its paragraph there."""
    lines = [(a, _words(text, stop)) for a, _, text in said]
    best = [_best(w, paras) for _, w in lines]
    found = [p.number for p, score in best if p is not None and score >= ANCHOR_MIN]
    if not found:
        return None
    middle = statistics.median_low(found)
    near = [p for p in found if abs(p - middle) <= ANCHOR_WINDOW]
    p0, p1 = min(near), max(near)
    inside = [p for p in paras if p0 <= p.number <= p1]
    confidence = _share(frozenset().union(*(w for _, w in lines)),
                        frozenset().union(*(p.words for p in inside)))  # fmt: skip
    window = [p for p in paras if p0 - ANCHOR_WINDOW <= p.number <= p1 + ANCHOR_WINDOW]
    start, offset = float(cue["start"]), float(cue["track_offset"])
    anchors = []
    for a, words in lines:
        para, score = _best(words, window)
        if para is not None and score >= ANCHOR_MIN:
            # the instant in the track from the passage really played
            anchors.append({"track_s": round(offset + a - start, 1), "segment": para.ids[0],
                            "score": round(score, 2)})  # fmt: skip
    return {"start": round(start, 3), "end": round(float(cue["end"]), 3), "track": cue["track"],
            "track_from": round(offset, 3), "chapter": chapter,
            "from_segment": inside[0].ids[0], "to_segment": inside[-1].ids[-1],
            "confidence": round(confidence, 2), "anchors": anchors}  # fmt: skip


def _key(scene: dict) -> tuple:
    return (scene.get("source"), scene.get("media_item"), scene.get("start"), scene.get("track"),
            scene.get("volume"))  # fmt: skip


def _order(scene: dict) -> tuple:
    where = tuple(str(scene.get(k)) for k in ("volume", "source", "media_item"))
    return (*where, float(scene.get("start") or 0))


def _owners_spans(project: Project, owned: list[dict]) -> list[tuple]:
    """``(source, media_item, tracks, start, end)`` of each owner's scene that says a track and a
    time span, ``tracks`` being every copy of its recording."""
    owned = [s for s in owned if all(s.get(k) is not None for k in ("track", "start", "end"))]
    if not owned:
        return []
    from fullcast.music.library import group, load_library
    from fullcast.music.sheets import load_sheets

    library, sheets = load_library(project), load_sheets(project)
    known = {t.id for t in library.tracks}
    return [(s.get("source"), s.get("media_item"),
             group(library, s["track"], sheets) if s["track"] in known else {s["track"]},
             float(s["start"]), float(s["end"])) for s in owned]  # fmt: skip


def _covered(use: dict, spans: list[tuple]) -> bool:
    return any(use["source"] == source and use["media_item"] == item and use["track"] in tracks
               and use["start"] < end and start < use["end"]
               for source, item, tracks, start, end in spans)  # fmt: skip


def link(project: Project, volume: str, *, out: Callable[[str], None] | None = None) -> int:
    """Link each use of a media item admitted for ``volume``, in the project's language, to the
    chapter and paragraphs of ``volume`` that resemble it most, from ``LINK_MIN``; write
    ``music/scenes.json``; return the number of scenes of ``volume`` found. No scene is
    proposed for a use an owner's scene covers, nor for one around which fewer than
    ``WORDS_MIN`` words are said; ``out`` is told how many of those there are."""
    from fullcast.music.recognize import usages
    from fullcast.text.chapters import volume_chapters

    stop = get_language(project.language).stop_words
    chapters = {c: _paragraphs(project, volume, c, stop) for c in volume_chapters(project, volume)}
    uses: list[tuple[dict, int, dict | None]] = []  # the use, its words said, its scene
    for media_item in media_source.media_items(project):
        if media_item.language != project.language:
            continue
        if not media_source.admitted(project, media_item, volume):
            continue
        cues = usages(project, media_item.source, media_item.code)
        if not cues:
            continue
        lines = spoken_text(project, media_item, for_volume=volume)
        for cue in cues:
            a, b = float(cue["start"]), float(cue["end"])
            said = [x for x in lines if a - LEAD_S <= x[0] <= b]
            found = [s for c, paras in chapters.items()
                     if (s := _scene(cue, said, c, paras, stop)) is not None]  # fmt: skip
            best = max(found, key=lambda s: s["confidence"], default=None)
            use = {"source": media_item.source, "media_item": media_item.code, "volume": volume,
                   "start": round(a, 3), "end": round(b, 3), "track": cue["track"]}  # fmt: skip
            words = frozenset().union(*(_words(text, stop) for _, _, text in said))
            uses.append((use, len(words), best))
    from fullcast.music.lock import music_lock

    with music_lock(project):  # a shared file of music/ (skills/reference/music.md, "The lock")
        old = load_scenes(project)
        kept = [s for s in old if s.get("volume") != volume or set(s) - _TOOL_KEYS]
        taken = {_key(s) for s in kept}
        spans = _owners_spans(project, [s for s in kept if set(s) - _TOOL_KEYS])
        new: list[dict] = []
        few = 0
        for use, words, best in uses:
            if _key(use) in taken or _covered(use, spans):
                continue
            if words < WORDS_MIN:
                few += 1
            elif best is not None and best["confidence"] >= LINK_MIN:
                found_at = {**use, **best}
                new.append({key: found_at[key] for key in _ORDER})
        scenes = sorted(kept + new, key=_order)
        if scenes or old:
            text = json.dumps({"format": FORMAT, "scenes": scenes}, ensure_ascii=False, indent=2)
            atomic_write_text(scenes_path(project), text + "\n")
    if few and out is not None:
        out(f"{few} use(s) of a source not linked: under {WORDS_MIN} words said around them")
    return len(new)
