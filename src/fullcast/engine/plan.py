"""The synthesis plan of a chapter: its annotation turned into an ordered list of takes.

For each chapter, in order:

1. neighbours of one voice in one paragraph are merged into one take (``runs``);
2. each merged take gets its reference (``casting.resolve``), its step count (``steps``);
3. its words are cut at sentence ends to the language's take length (``speech.chunks``);
4. each piece is turned into the text sent (lexicon, language rules, ``pronounce=``:
   ``speech``); a speech tag is written behind the end of the line before it (``carrier``);
   for a timbre-only voice, the text never opens with a parenthesised group, which the
   engine would obey as an instruction (``speech.without_opening_parenthesis``); a piece
   cut between an abbreviation and its name is read with the next piece's first word
   (``speech.said_at_cut``: "…de M." is said "…de Monsieur.");
5. each take gets its pause (``pauses``), its retake number and its key (``keys``).

A chapter whose lines cannot all be cast is refused as a whole, with every need listed.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from fullcast import filememo
from fullcast.annotation.model import NARRATOR, Annotation, load_annotation
from fullcast.casting.cast import Cast
from fullcast.casting.needs import Need, missing_needs
from fullcast.casting.resolve import default_register, resolve
from fullcast.engine import carrier as carriers
from fullcast.engine.keys import FileHashes, line_key, take_key
from fullcast.engine.pauses import pause_before
from fullcast.engine.retakes import Retakes
from fullcast.engine.runs import Run, merge_runs
from fullcast.engine.settings import PlanSettings
from fullcast.engine.speech import (
    chunks,
    prepare_again,
    said_at_cut,
    speak,
    without_opening_parenthesis,
)
from fullcast.engine.steps import steps_for
from fullcast.engine.take import Plan, Skipped, Take
from fullcast.languages import project_language
from fullcast.languages.base import Language
from fullcast.spoilers import FullcastError
from fullcast.text.lexicon import Lexicon

__all__ = ["Plan", "PlanContext", "PlanError", "build_plan", "plan_chapter"]


class PlanError(FullcastError):
    """A chapter that cannot be planned; ``needs`` lists every line that cannot be cast."""

    def __init__(self, message: str, /, details: Any = None, *, needs=(), **kwargs: Any) -> None:
        super().__init__(message, details, **kwargs)
        self.needs: tuple[Need, ...] = tuple(needs)


@dataclass
class PlanContext:
    """What planning a volume needs, loaded once for all its chapters."""

    root: Path
    cast: Cast
    lexicon: Lexicon
    language: Language
    settings: PlanSettings
    hashes: FileHashes
    retake_of: Callable[[str], int] = lambda _line: 0
    _transcripts: dict[Path, str] = field(default_factory=dict)
    _shown: dict[Path, str] = field(default_factory=dict)

    @classmethod
    def load(
        cls, project: Any, volume: str, hashes: FileHashes | None = None, *, rehash: bool = False
    ) -> PlanContext:
        retakes = Retakes.load(project, volume)
        return cls(
            root=Path(project.root),
            cast=Cast.load(project, volume),
            lexicon=Lexicon.load(project),
            language=project_language(project),
            settings=PlanSettings.for_volume(project, volume),
            hashes=hashes if hashes is not None else FileHashes.for_project(project, rehash=rehash),
            retake_of=retakes.number,
        )

    def shown(self, path: Path) -> str:
        """A path as the plan gives it: relative to the project (POSIX) when inside it."""
        if path not in self._shown:
            try:
                shown = path.resolve().relative_to(self.root.resolve()).as_posix()
            except ValueError:
                shown = path.as_posix()
            self._shown[path] = shown
        return self._shown[path]

    def transcript(self, path: Path) -> str:
        if path not in self._transcripts:
            self._transcripts[path] = filememo.text(path).strip()
        return self._transcripts[path]


def needs_error(
    project: Any, volume: str, needs: list[Need], where: Path | None = None
) -> PlanError:
    """One error listing every need (``where``: the chapter, or the volume)."""
    from fullcast.casting.commands import describe_need

    return PlanError(
        "{where}: {count} need(s) over {lines} line(s) block the plan; "
        "run `fullcast cast check` for the list",
        {f"{n + 1:03d}": describe_need(need) for n, need in enumerate(needs)},
        needs=needs,
        project=project,
        volume=volume,
        where=where or Path(volume),
        count=len(needs),
        lines=sum(need.count for need in needs),
    )


def plan_chapter(annotation: Annotation, context: PlanContext, *, merge: bool = True) -> Plan:
    """The plan of one chapter. ``merge=False``: one take per segment at least (a chapter
    read line by line, such as an opening or credits)."""
    needs = missing_needs([annotation], context.cast)
    if needs:
        where = Path(annotation.volume) / annotation.chapter
        raise needs_error(context.cast.project, annotation.volume, needs, where)
    runs = merge_runs(annotation.segments, context.language, merge=merge)
    takes: list[Take] = []
    skipped: list[Skipped] = []
    previous: tuple[int, int] | None = None
    for index, run in enumerate(runs):
        if not run.is_read:
            if run.pieces[0].kind != "break":
                reason = "silent" if run.pieces[0].kind == "silent" else "ignored"
                skipped.append(Skipped(run.ids, reason))
            continue
        made = _run_takes(run, runs[index - 1] if index else None, context)
        if not made:
            skipped.append(Skipped(run.ids, "nothing_to_say"))
        for fields in made:
            pause = pause_before(context.settings.pauses, run.segment, index, previous)
            takes.append(_take(fields, pause, context))
            previous = (index, run.segment.para)
    return Plan(annotation.volume, annotation.chapter, tuple(takes), tuple(skipped))


def _run_takes(run: Run, previous: Run | None, context: PlanContext) -> list[dict[str, Any]]:
    """The takes of one merged run, without pause and key yet."""
    language, lexicon, segment = context.language, context.lexicon, run.segment
    pieces = chunks(segment.text, language)
    readings = [
        speak(
            piece,
            lexicon,
            language,
            segment.pronounce,
            following=pieces[i + 1] if i + 1 < len(pieces) else "",
        )
        for i, piece in enumerate(pieces)
    ]
    if not any(readings):
        return []
    resolution = resolve(segment, context.cast)
    steps = steps_for(segment, resolution.key, context.settings, language, segment.text)
    carrier = ""
    kept: list[str] = []  # what an override of the line before wrote on the book's words
    if carriers.has_carrier(previous, run, language):
        carrier = carriers.carrier_for(previous, lexicon, language, kept)  # type: ignore[arg-type]
    shared = {
        "segment_ids": run.ids,
        "voice": resolution.voice,
        "ref_key": resolution.key,
        "ref_path": resolution.ref,
        "lora_path": resolution.lora,
        "timbre_only": resolution.timbre_only,
        "steps": steps,
        "is_shout": default_register(segment) == "shout",
    }
    out = []
    for number, original_piece in enumerate(pieces):
        tag_text = said_carrier = ""
        original = original_piece
        # a cut right after "M." before its name: the next piece says it is "Monsieur"
        following = pieces[number + 1] if number + 1 < len(pieces) else ""
        piece = said_at_cut(original_piece, following, language)
        if carrier and number == 0:
            # carrier and tag are each made ready once (lexicon, rules; the tag's own
            # pronounce= on the tag only), then joined: the cut finds exactly those words
            comma = carriers.joins_with_comma(piece)
            tag_text = readings[number]
            # the carrier's words already went through the lexicon with their line (a
            # respelling's hyphen is no stutter the second time either)
            said_carrier = prepare_again(carrier, language, kept)
            original = carriers.with_carrier(carrier, original_piece, language, comma)
            if not tag_text or not said_carrier:
                continue
            if resolution.timbre_only:
                said_carrier = without_opening_parenthesis(said_carrier, language)
            text = carriers.with_carrier(said_carrier, tag_text, language, comma)
        else:
            text = readings[number]
            if not text:
                continue
        if resolution.timbre_only:
            # without a transcript, an opening "(...)" is obeyed as an instruction, not said
            text = without_opening_parenthesis(text, language)
        out.append(
            {
                **shared,
                "text": text,
                "original": original,
                "carrier": said_carrier,
                "tag_text": tag_text,
            }
        )
    return out


def _take(fields: dict[str, Any], pause: float, context: PlanContext) -> Take:
    ref: Path = fields.pop("ref_path")
    lora: Path | None = fields.pop("lora_path")
    timbre_only = fields["timbre_only"]
    ref_text = None if timbre_only else context.transcript(ref.with_suffix(".txt"))
    ref_sha = context.hashes.file(ref)
    lora_sha = context.hashes.lora(lora) if lora is not None else None
    line = line_key(
        text=fields["text"],
        carrier=fields["carrier"],
        tag_text=fields["tag_text"],
        ref_sha=ref_sha,
        ref_text=ref_text,
        lora_sha=lora_sha,
        steps=fields["steps"],
        is_shout=fields["is_shout"],
        original=fields["original"],
        voice_peaks=fields["voice"] != NARRATOR,
    )
    retake = context.retake_of(line)
    key = take_key(
        text=fields["text"],
        ref_sha=ref_sha,
        ref_text=ref_text,
        lora_sha=lora_sha,
        cfg=context.settings.cfg,
        steps=fields["steps"],
        timbre_only=timbre_only,
        carrier=fields["carrier"],
        tag_text=fields["tag_text"],
        seeds=context.settings.seeds,
        fallback_seeds=context.settings.fallback_seeds,
        retake=retake,
        is_shout=fields["is_shout"],
        original=fields["original"],
        language=context.language.code,
        voice_peaks=fields["voice"] != NARRATOR,
    )
    return Take(
        key=key,
        line_key=line,
        ref=context.shown(ref),
        ref_text=ref_text,
        lora=context.shown(lora) if lora is not None else None,
        ref_sha=ref_sha,
        lora_sha=lora_sha,
        cfg=context.settings.cfg,
        retake=retake,
        pause_before=pause,
        **fields,
    )


def chapter_annotation(project: Any, volume: str, chapter: str) -> Annotation:
    project.volume_settings(volume)  # validates the name
    return load_annotation(project.annotations_dir / volume / f"{chapter}.json")


def build_plan(
    project: Any, volume: str, chapter: str, *, context: PlanContext | None = None
) -> Plan:
    """The plan of ``chapter`` of ``volume``. Raises ``PlanError`` listing every need when
    a line cannot be cast. A chapter listed in ``[engine] unmerged_chapters`` is read line
    by line. ``context``: reuse one loaded for the volume (planning several chapters); file
    hashes are saved to ``build/`` when it is not given."""
    own = context is None
    context = context or PlanContext.load(project, volume)
    merge = context.settings.merges(chapter)
    plan = plan_chapter(chapter_annotation(project, volume, chapter), context, merge=merge)
    if own:
        context.hashes.save()
    return plan
