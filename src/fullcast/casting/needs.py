"""What a volume still needs before generation: voices, references, transcripts, approvals.

Each ``Need`` carries story information (voice names, example lines): show it only through
``spoilers.redact`` so that it is hidden past ``read_up_to``.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from fullcast import filememo
from fullcast.annotation.model import Annotation, Segment, strip_marks
from fullcast.casting import bank_refs
from fullcast.casting.cast import Cast
from fullcast.casting.cast_file import Voice
from fullcast.casting.errors import CastingError
from fullcast.casting.resolve import Resolution, resolve

# Order of the report: what blocks the most first.
KINDS = ("voice", "ref", "family", "ref_file", "transcript", "lora", "approval", "decision")
EXAMPLE_IDS = 5
EXAMPLE_TEXTS = 3
EXAMPLE_LENGTH = 120


@dataclass(frozen=True)
class Need:
    """``kind``: ``voice`` (no voice for the line), ``ref`` (forced ref missing), ``family``
    (no reference for the emotion and no written fallback), ``ref_file`` (reference audio
    missing), ``transcript`` (``.txt`` missing or empty), ``approval`` (voice of the narrator,
    a main or the narrating character not approved, or any voice the owner refused),
    ``decision`` (no voice or family).
    ``voice`` is the cast.json voice, except for ``decision`` and for a ``voice`` need whose
    line names no character with a voice (then the annotated name); ``key`` the reference key
    concerned (for a ``voice`` need, the key its lines will need once the voice is in
    cast.json: a forced ``ref=``, else the family); ``path`` the file missing (``ref_file``,
    ``transcript``, ``lora``), relative to the project (``bank:...`` for one of the
    voice bank); ``lora`` (LoRA folder missing).
    ``hint`` joins every distinct hint of the lines grouped."""

    kind: str
    voice: str | None
    key: str | None
    count: int
    segment_ids: tuple[str, ...]
    examples: tuple[str, ...] = ()
    hint: str = ""
    path: str | None = None


@dataclass
class _Tally:
    count: int = 0
    ids: list[str] = field(default_factory=list)
    examples: list[str] = field(default_factory=list)
    hints: list[str] = field(default_factory=list)
    path: str | None = None

    def add(self, ident: str, text: str, hint: str) -> None:
        self.count += 1
        if len(self.ids) < EXAMPLE_IDS:
            self.ids.append(ident)
        words = strip_marks(text, "\"“«‘'「『", "\"”»’'」』")[:EXAMPLE_LENGTH]
        if len(self.examples) < EXAMPLE_TEXTS and words:
            self.examples.append(words)
        if hint and hint not in self.hints:  # every distinct hint: each true for some lines
            self.hints.append(hint)


class _Disk:
    """Existence checks with exact letter case, from cached folder listings."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.listings: dict[Path, set[str] | None] = {}

    def _listing(self, folder: Path) -> set[str] | None:
        if folder not in self.listings:
            try:
                self.listings[folder] = {p.name for p in folder.iterdir()}
            except OSError:
                self.listings[folder] = None
        return self.listings[folder]

    def find(self, path: Path) -> str:
        """``ok``, ``missing`` or ``case`` (exists only with another letter case). An exact
        name wins over a name that differs only by case (case-sensitive disks)."""
        try:
            parts = path.relative_to(self.root).parts
            folder = self.root
        except ValueError:
            parts, folder = path.parts[1:], Path(path.anchor)
        verdict = "ok"
        for part in parts:
            names = self._listing(folder)
            if names is None:
                return "missing"
            if part not in names:
                other = next((n for n in sorted(names) if n.casefold() == part.casefold()), None)
                if other is None:
                    return "missing"
                verdict, part = "case", other
            folder = folder / part
        return verdict


LORA_CONFIG = "lora_config.json"


def _lora_problem(path: Path) -> str | None:
    """The engine loads a LoRA folder holding ``lora_config.json`` and the weights."""
    if path.is_file():
        return "a LoRA is a folder holding lora_config.json and the weights, not a single file"
    if not path.is_dir():
        return "the LoRA folder does not exist"
    if not (path / LORA_CONFIG).is_file():
        return "the LoRA folder holds no lora_config.json"
    return None


APPROVAL_HINT = "this volume's block in cast.json changed the recordings: approve it there"


def _approval_hint(voice: Voice) -> str:
    if voice.approval_stale:
        day = (voice.approval or {}).get("date", "?")
        return (
            f"changed since its approval on {day}: {', '.join(voice.approval_stale)}; listen "
            "again (fullcast audition) and run fullcast cast approve"
        )
    if voice.block_changed:
        return APPROVAL_HINT
    return "listen (fullcast audition), then run fullcast cast approve"


def _refusal_hint(refusal: Mapping[str, str]) -> str:
    return (
        f"refused by the owner on {refusal['at'][:10]}: read why (fullcast remarks list), then "
        f"run fullcast remarks done {refusal['id']} once the voice is changed or the owner "
        "agreed to keep it"
    )


CASE_HINT = "the letter case differs from the file on disk"


def _file_problem(disk: _Disk, resolution: Resolution) -> tuple[str, Path, str] | None:
    if bank_refs.reads_bank(disk.root, resolution.ref):
        return _bank_problem(resolution)
    found = disk.find(resolution.ref)
    if found != "ok" or not resolution.ref.is_file():
        return "ref_file", resolution.ref, CASE_HINT if found == "case" else ""
    if resolution.timbre_only:
        return None
    path = resolution.transcript
    found = disk.find(path)
    try:
        empty = found != "ok" or not filememo.text(path, "utf-8").strip()
    except (OSError, UnicodeDecodeError):
        empty = True
    return ("transcript", path, CASE_HINT if found == "case" else "") if empty else None


def _bank_problem(resolution: Resolution) -> tuple[str, Path, str] | None:
    """As ``_file_problem``, for a reference read from the voice bank."""
    if not resolution.ref.is_file():
        return "ref_file", resolution.ref, bank_refs.problem()
    if resolution.timbre_only:
        return None
    path = resolution.transcript
    if not path.is_file():
        return "transcript", path, bank_refs.problem()
    try:
        empty = not filememo.text(path, "utf-8").strip()
    except (OSError, UnicodeDecodeError):
        empty = True
    return ("transcript", path, "") if empty else None


def readable(cast: Cast, annotations: Iterable[Annotation]) -> Callable[[Segment], bool]:
    """Whether the plan resolves a reference for a segment of ``annotations``: what the
    plan will resolve is what the needs judge (one rule for both). Not a break, silent or
    ignored, and either something left to say once the lexicon and the language rules ran
    (a French "Pff…" alone is skipped by the plan: no voice, reference or approval), or the
    longest piece of a merged take that says something (« Grrr… » merged with « Non. »: the
    take is read with the growl's emotion, so its reference is needed). Built once per
    pass, from the same annotation objects the pass reads."""
    from fullcast.engine.runs import merge_runs
    from fullcast.engine.settings import PlanSettings
    from fullcast.engine.speech import speak, spoken_words
    from fullcast.languages import project_language
    from fullcast.text.lexicon import Lexicon, LexiconError

    language = project_language(cast.project)
    try:
        lexicon = Lexicon.load(cast.project)
    except LexiconError:
        lexicon = Lexicon()  # check reports the file separately

    def says(segment: Segment, text: str) -> bool:
        return bool(speak(text, lexicon, language, segment.pronounce))

    resolved: set[int] = set()  # the longest pieces of merged takes that say something
    settings: dict[str, Any] = {}
    for annotation in annotations:
        volume = annotation.volume
        if volume not in settings:
            try:
                settings[volume] = PlanSettings.for_volume(cast.project, volume)
            except Exception:  # noqa: BLE001 - a bad project file is reported elsewhere
                settings[volume] = None
        found = settings[volume]
        merge = found.merges(annotation.chapter) if found is not None else True
        for run in merge_runs(annotation.segments, language, merge=merge):
            if run.is_read and len(run.pieces) > 1 and says(run.segment, run.segment.text):
                resolved.add(id(run.longest))

    # answered once per segment, for the passes that share it (the segment is held: its id
    # names no other one)
    answers: dict[int, tuple[Segment, bool]] = {}

    def reads(segment: Segment) -> bool:
        if segment.kind in ("break", "silent") or segment.ignore:
            return False
        if id(segment) not in answers:
            found = id(segment) in resolved or says(segment, spoken_words(segment, language))
            answers[id(segment)] = segment, found
        return answers[id(segment)][1]

    return reads


def _shown(cast: Cast, path: Path) -> str:
    return bank_refs.shown(cast.project.root, path)


def missing_needs(
    annotations: Iterable[Annotation],
    cast: Cast,
    reads: Callable[[Segment], bool] | None = None,
) -> list[Need]:
    """Every need of the lines of ``annotations`` (one volume), grouped by kind, voice and
    key, most lines first within a kind. Empty when the volume can be generated. ``reads``:
    ``readable`` of these same annotations, when several passes share it."""
    tallies: dict[tuple[str, str | None, str | None], _Tally] = {}
    files: dict[tuple[Path, bool], tuple[str, Path, str] | None] = {}
    loras: dict[Path, str | None] = {}
    disk = _Disk(Path(cast.project.root))

    def note(kind, voice, key, ident, text, hint: str = "", path: Path | None = None) -> None:
        shown = _shown(cast, path) if path else None
        tally = tallies.setdefault((kind, voice, key), _Tally(path=shown))
        tally.add(ident, text, hint)

    annotations = list(annotations)
    reads = reads or readable(cast, annotations)
    for annotation in annotations:
        for segment in annotation.segments:
            if not reads(segment):
                continue
            ident = f"{annotation.chapter}/{segment.id}"
            # approval first: listed even when the line also fails for another reason
            requested = cast.voice_name(segment.voice) if segment.voice else None
            if requested in cast.voices and requested in cast.refused:
                note("approval", requested, None, ident, segment.text,
                     _refusal_hint(cast.refused[requested]))  # fmt: skip
            elif (
                requested in cast.voices
                and cast.requires_approval(requested)
                and not cast.voices[requested].approved
            ):
                note("approval", requested, None, ident, segment.text,
                     _approval_hint(cast.voices[requested]))  # fmt: skip
            try:
                resolution = resolve(segment, cast)
            except CastingError as error:
                details = error.details if isinstance(error.details, dict) else {}
                kind = error.need or "decision"
                if kind == "voice" and details.get("cast_voice"):
                    # a voice not in cast.json yet: what each of its references will read,
                    # so that the recordings can be chosen before the first ``cast add``
                    voice, key = details["cast_voice"], segment.ref or segment.family
                elif kind == "voice" or kind == "decision":
                    voice, key = segment.voice, None
                else:
                    voice = requested
                    key = details.get("ref") if kind == "ref" else details.get("family")
                note(kind, voice, key, ident, segment.text, details.get("hint", ""))
                continue
            check = (resolution.ref, resolution.timbre_only)
            if check not in files:
                files[check] = _file_problem(disk, resolution)
            if files[check]:
                kind, path, hint = files[check]
                note(kind, resolution.voice, resolution.key, ident, segment.text, hint, path)
            if resolution.lora is not None:
                if resolution.lora not in loras:
                    loras[resolution.lora] = _lora_problem(resolution.lora)
                if loras[resolution.lora]:
                    hint = loras[resolution.lora]
                    note("lora", resolution.voice, None, ident, segment.text, hint, resolution.lora)
    needs = [
        Need(
            kind, voice, key, t.count, tuple(t.ids), tuple(t.examples), " | ".join(t.hints), t.path
        )
        for (kind, voice, key), t in tallies.items()
    ]
    return sorted(needs, key=lambda n: (KINDS.index(n.kind), -n.count, str(n.voice), str(n.key)))


def speaking_voices(annotations: Iterable[Annotation], cast: Cast) -> set[str]:
    """The cast.json voices the lines of ``annotations`` are read with (a borrowed voice gives
    its lender), a line still missing a reference included."""
    annotations = list(annotations)
    reads = readable(cast, annotations)
    found = (
        cast.entry(cast.voice_name(segment.voice) or "")
        for annotation in annotations
        for segment in annotation.segments
        if segment.voice and reads(segment)
    )
    return {entry[0] for entry in found if entry}


def fallback_lines(
    annotations: Iterable[Annotation],
    cast: Cast,
    reads: Callable[[Segment], bool] | None = None,
) -> Counter[str]:
    """Lines that use a fallback written in cast.json, by the voice that carries them
    (``reads``: as ``missing_needs``)."""
    counts: Counter[str] = Counter()
    annotations = list(annotations)
    reads = reads or readable(cast, annotations)
    for annotation in annotations:
        for segment in annotation.segments:
            if not reads(segment):
                continue
            try:
                resolution = resolve(segment, cast)
            except CastingError:
                continue
            if resolution.fallback:
                counts[resolution.voice] += 1
    return counts
