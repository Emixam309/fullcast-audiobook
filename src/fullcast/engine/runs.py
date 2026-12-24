"""Neighbouring segments of one voice, read in one take.

A sentence cut without a change of voice sounds wrong when read in two takes ("Who is she?"
followed by the narrator's "I wondered." in another take of the same voice). So consecutive
segments of one annotated voice in one paragraph are read in one breath, except:

- a segment that starts a scene, or asks for a pause before it;
- a segment that forces another reference (``ref=``) than the merged take;
- an incantation or a shout next to an ordinary line (they have their own references, and a
  plain sentence read with an incantation came out in the incantation's voice);
- a segment not read (``ignore``, ``silent``, ``break``) between or on either side;
- a chapter that must not merge at all (an opening or credits read line by line).
"""

from __future__ import annotations

import dataclasses
from dataclasses import dataclass

from fullcast.annotation.model import Segment
from fullcast.casting.resolve import default_register
from fullcast.engine.settings import SPECIAL_REGISTERS
from fullcast.engine.speech import spoken_words
from fullcast.languages.base import Language


@dataclass(frozen=True)
class Run:
    """Segments read in one take. ``segment`` carries the merged words (``text``, quote
    marks removed) and the decisions used: those of the longest piece for the voice's
    emotion, those of the first piece for its place (paragraph, scene, pause)."""

    pieces: tuple[Segment, ...]
    segment: Segment
    longest: Segment

    @property
    def ids(self) -> tuple[str, ...]:
        return tuple(p.id for p in self.pieces)

    @property
    def is_read(self) -> bool:
        first = self.pieces[0]
        return first.kind not in ("break", "silent") and not first.ignore

    @property
    def is_tag(self) -> bool:
        """Every piece is a dialogue tag: a tag merged with the narration after it is not
        said alone, so it needs no carrier."""
        return all(p.kind == "narr" and p.dialogue_tag for p in self.pieces)


def longer(current: Segment, candidate: Segment) -> Segment:
    """The piece whose emotion a merged take keeps: the longest text; the earlier one on a
    tie. (The tool this one replaces meant the same but compared a text's length with a
    field count, so that the later piece nearly always won: see the plan report.)"""
    return candidate if len(candidate.text) > len(current.text) else current


def _special(segment: Segment) -> bool:
    return default_register(segment) in SPECIAL_REGISTERS


def _joins(run: Run, segment: Segment) -> bool:
    return (
        run.is_read
        and segment.kind not in ("break", "silent")
        and not segment.ignore
        and segment.voice == run.longest.voice
        and segment.para == run.segment.para
        and not segment.scene
        and not segment.pause_before
        and segment.ref == run.longest.ref
        and _special(segment) == _special(run.longest)
    )


def _single(segment: Segment, language: Language) -> Run:
    words = spoken_words(segment, language) if segment.kind == "quote" else segment.text.strip()
    said = segment if words == segment.text else dataclasses.replace(segment, text=words)
    return Run((segment,), said, segment)


def merge_runs(
    segments: tuple[Segment, ...] | list[Segment], language: Language, *, merge: bool = True
) -> list[Run]:
    """Segments grouped into takes (see the module docstring), in order."""
    runs: list[Run] = []
    sep = " " if language.spaced else ""
    for segment in segments:
        single = _single(segment, language)
        if not (merge and runs and _joins(runs[-1], segment)):
            runs.append(single)
            continue
        run = runs[-1]
        long = longer(run.longest, segment)
        first = run.pieces[0]
        pronounce = run.segment.pronounce + tuple(
            p for p in segment.pronounce if p not in run.segment.pronounce
        )
        merged = dataclasses.replace(
            long,
            id=first.id,
            para=first.para,
            text=run.segment.text.rstrip() + sep + single.segment.text.lstrip(),
            dialogue_tag=first.dialogue_tag,
            scene=first.scene,
            pause_before=first.pause_before,
            pronounce=pronounce,
        )
        runs[-1] = Run((*run.pieces, segment), merged, long)
    return runs
