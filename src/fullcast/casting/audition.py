"""``fullcast audition <vol>``: hear the voices of a volume before it is generated.

One folder per voice, and in it, for each reference of that voice: the reference as the
engine hears it (``<key>.reference.wav``: mono, loudness evened out, silence added) and one
real line of the volume read with it (``<key>.example.wav``). One file per reference and per
example, never one long file with announcements.

The example is a line of the volume's own plan: the take the book will use, made by the
same path as ``fullcast generate`` (``engine.generate.make_takes``) and kept in the take
cache, so generating the volume later reuses it. Of the lines of a voice and a reference,
the first is skipped (often a short call) and the one of middle length among the others is
taken; a speech tag read with its carrier is taken only when there is nothing else.

A reference that no line of the volume reads with (no line of its emotion, none sent to it
by a fallback, its lines all shouted) reads one of the voice's real lines: the line a
fallback written in cast.json would send to it first, else the longest within the usual
length (3 words or more, one take at most). ``listen.txt`` says that no line reads with it,
the line's own annotation, and why it was chosen. That take is the audition's only: no plan
reads a line so.

A line read through a fallback written in cast.json is read with the fallback's reference,
so the example of that reference may be a line of its own emotion: by default the lines a
fallback sends there get no example of their own, and are first heard in the book. With
``--fallbacks``, each reference's example is one of its own lines (when it has some), and
each fallback the voice's lines use gets one example more (``<key>.fallback-<from>.example
.wav``): a take of the volume like the others, so generating the volume reuses it.

Only voices not approved yet, by default (``--all``, ``--voices``). Lines that cannot be cast
(no reference for an emotion, a missing file) are left out and listed with what to do; no
fallback is ever chosen for them. Past ``read_up_to`` folder and file names are anonymous
(``voice-01/ref-01.example.wav``); names, lines and the approve commands go to
``build/private/``.
"""

from __future__ import annotations

import dataclasses
import json
import shutil
import time
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from fullcast import spoilers
from fullcast.annotation.model import Segment
from fullcast.casting.approval import record_audition
from fullcast.casting.cast import Cast
from fullcast.casting.errors import CastingError
from fullcast.casting.needs import Need, _Disk, _file_problem, missing_needs, readable
from fullcast.casting.prepare import slug
from fullcast.casting.resolve import resolve
from fullcast.quality.transcript import read_take_record
from fullcast.spoilers import FullcastError, atomic_write_text

LISTING = "listen.txt"
LABELS_FILE = "audition-{volume}.json"  # under build/private/, past read_up_to


class AuditionError(FullcastError):
    pass


@dataclass
class Example:
    """The example of one voice and one reference key."""

    voice: str  # the voice approved (a borrowed voice plays its lender's references)
    key: str
    take: Any  # engine.take.Take
    line: str  # chapter/segment
    text: str  # the book's words of the take
    lines: int  # lines of this voice read with this key in the volume
    families: list[str]
    fallback: bool
    # set when no line of the voice reads with this key: the line's own annotation (family,
    # register; ``borrowed``), and why that line was chosen (``why``)
    borrowed: str | None = None
    why: str = ""
    # set for the example of a fallback (``--fallbacks``): the key its lines ask for, sent by
    # the fallback written in cast.json to this reference
    via: str | None = None


@dataclass
class AuditionPlan:
    voices: list[str]
    examples: list[Example]
    missing: list[Need]
    plan_takes: list[Any]


@dataclass
class Heard:
    """One file pair of the audition folder."""

    example: Example
    reference: Path
    sample: Path | None  # None: the take failed
    prepared: bool  # the reference as the engine hears it (False: the original file)
    score: float | None = None  # the verdict of the kept take, when under the threshold


@dataclass
class AuditionResult:
    volume: str
    folder: Path
    heard: list[Heard] = field(default_factory=list)
    missing: list[Need] = field(default_factory=list)
    labels: dict[str, str] = field(default_factory=dict)  # anonymous name -> voice
    failed: int = 0
    hidden: bool = False  # the volume is past read_up_to: nothing is named on screen
    commands: dict[str, str] = field(default_factory=dict)  # voice -> its approve command


def _listening(cast: Cast) -> Cast:
    """The cast with every voice approved and none refused: an audition is how a voice gets
    approved, so approval does not stop its lines here (nor does it enter a take's key)."""
    voices = {n: dataclasses.replace(v, approved=True) for n, v in cast.voices.items()}
    return dataclasses.replace(cast, voices=voices, refused={})


def _castable(segment: Segment, cast: Cast, disk: _Disk) -> bool:
    """Whether the line can be read: a reference resolved, its files there."""
    if segment.kind in ("break", "silent") or segment.ignore:
        return True
    try:
        resolution = resolve(segment, cast)
    except CastingError:
        return False
    if _file_problem(disk, resolution):
        return False
    lora = resolution.lora
    return lora is None or (lora / "lora_config.json").is_file()


def _pick(takes: list[Any]) -> Any:
    """Not the first line; of the others, the middle length (ties: the earliest)."""
    plain = [t for t in takes if not t.carrier] or takes
    pool = plain[1:] if len(plain) > 1 else plain
    ranked = sorted(enumerate(pool), key=lambda p: (len(p[1].original), p[0]))
    return ranked[(len(ranked) - 1) // 2][1]


def _fallback_from(segment: Segment, cast: Cast, name: str) -> str | None:
    """The key of ``segment`` that a fallback of voice ``name`` sends elsewhere, as
    ``resolve`` finds it; None when the line reads with a reference of its own."""
    from fullcast.casting.resolve import candidates

    try:
        if not resolve(segment, cast).fallback:
            return None
    except CastingError:
        return None
    voice = cast.entry(name)[1]  # type: ignore[index]
    keys = candidates(segment, cast.nuances)
    return next((k for k in keys if k in voice.fallbacks), None)


def plan_audition(
    project: Any,
    volume: str,
    voices: Iterable[str] = (),
    *,
    every: bool = False,
    fallbacks: bool = False,
) -> AuditionPlan:
    """What to make heard for ``volume`` (module docstring). ``fallbacks``: one example more
    for each fallback the lines use, and each reference's own example from its own lines."""
    from fullcast.casting.commands import volume_annotations
    from fullcast.engine.plan import PlanContext, plan_chapter

    annotations = volume_annotations(project, volume)
    if not annotations:
        raise AuditionError(
            "no annotation in {folder}", folder=project.annotations_dir / volume, project=project
        )
    context = PlanContext.load(project, volume)
    real = context.cast
    listening = _listening(real)
    context.cast = listening
    requested: dict[tuple[str, str], str] = {}
    present: list[str] = []
    reads = readable(real, annotations)
    for annotation in annotations:
        for segment in annotation.segments:
            if not reads(segment):
                continue
            name = real.voice_name(segment.voice) if segment.voice else None
            if name is None or name not in real.voices:
                continue
            requested[(annotation.chapter, segment.id)] = name
            if name not in present:
                present.append(name)
    asked = list(voices)
    if asked:
        unknown = [v for v in asked if v not in present]
        if unknown:
            raise AuditionError(
                "{count} voice(s) asked read no line of {where}", {"voices": unknown},
                count=len(unknown), where=Path(volume), volume=volume, project=project,
            )  # fmt: skip
        chosen = [v for v in present if v in asked]
    elif every:
        chosen = present
    else:
        chosen = [v for v in present if not real.voices[v].approved]
    missing = [
        need
        for need in missing_needs(annotations, listening)
        if need.kind != "approval"
        and (
            need.voice in chosen  # a cast.json voice
            or (not asked and need.kind in ("voice", "decision"))  # an annotated name, no voice
        )
    ]
    disk = _Disk(project.root)
    plans = []
    for annotation in annotations:
        kept = tuple(
            s for s in annotation.segments if not reads(s) or _castable(s, listening, disk)
        )
        trimmed = dataclasses.replace(annotation, segments=kept)
        merge = context.settings.merges(annotation.chapter)
        plans.append(plan_chapter(trimmed, context, merge=merge))
    context.hashes.save()
    groups: dict[tuple[str, str], list[Any]] = {}
    where: dict[str, str] = {}
    lines: dict[tuple[str, str], set[tuple[str, str]]] = {}
    families: dict[tuple[str, str], set[str]] = {}
    sent: dict[tuple[str, str], bool] = {}
    own: dict[tuple[str, str], list[Any]] = {}  # the takes read with their own key
    through: dict[tuple[str, str, str], list[Any]] = {}  # (voice, key, from): by a fallback
    through_lines: dict[tuple[str, str, str], set[tuple[str, str]]] = {}
    by_id = {(a.chapter, s.id): s for a in annotations for s in a.segments}
    for plan in plans:
        for take in plan.takes:
            name = requested.get((plan.chapter, take.segment_ids[0]))
            if name not in chosen:
                continue
            key = (name, take.ref_key)
            if take.key not in where:
                where[take.key] = f"{plan.chapter}/{take.segment_ids[0]}"
            groups.setdefault(key, []).append(take)
            segment = by_id[(plan.chapter, take.segment_ids[0])]
            families.setdefault(key, set()).add(segment.family or "?")
            lines.setdefault(key, set()).update((plan.chapter, s) for s in take.segment_ids)
            source = _fallback_from(segment, listening, name)
            sent[key] = sent.get(key, False) or source is not None
            if source is None:
                own.setdefault(key, []).append(take)
            else:
                through.setdefault((*key, source), []).append(take)
                through_lines.setdefault((*key, source), set()).update(
                    (plan.chapter, s) for s in take.segment_ids
                )
    examples = []
    picked: dict[tuple[str, str], Any] = {}
    for key in sorted(groups, key=lambda k: (chosen.index(k[0]), k[1])):
        take = _pick((own.get(key) if fallbacks else None) or groups[key])
        picked[key] = take
        examples.append(
            Example(
                voice=key[0], key=key[1], take=take, line=where[take.key],
                text=take.original, lines=max(len(lines.get(key, ())), 1),
                families=sorted(families.get(key, ())), fallback=sent.get(key, False),
            )
        )  # fmt: skip
    for (name, ref_key, source), takes in sorted(through.items()) if fallbacks else ():
        if picked.get((name, ref_key)) in takes:
            continue  # the reference's example is already a line of this fallback
        take = _pick(takes)
        examples.append(
            Example(
                voice=name, key=ref_key, take=take, line=where[take.key], text=take.original,
                lines=len(through_lines[(name, ref_key, source)]), families=[source],
                fallback=True, via=source,
            )
        )  # fmt: skip
    every_take = [t for plan in plans for t in plan.takes]
    for name in chosen:
        found = real.entry(name)
        for key in sorted(found[1].refs) if found else ():
            if (name, key) in groups:
                continue
            example = _borrowed(name, key, annotations, requested, context, listening)
            if example is not None:
                examples.append(example)
                every_take.append(example.take)
    examples.sort(key=lambda e: (chosen.index(e.voice), e.key, e.via or ""))
    return AuditionPlan(chosen, examples, missing, every_take)


def _within_bounds(text: str, language: Any) -> bool:
    """The usual length of a line: enough words to be judged, one take at most."""
    from fullcast.quality.text_check import LANGUAGE_MIN_WORDS

    words = len(language.tokens(text))
    return words >= LANGUAGE_MIN_WORDS and len(text.strip()) <= language.max_chunk_chars


def _borrowed(
    name: str,
    key: str,
    annotations: list[Any],
    requested: dict[tuple[str, str], str],
    context: Any,
    listening: Cast,
) -> Example | None:
    """The example of a reference no line of ``name`` uses: one of the voice's real lines
    of another emotion read with it. The line a written fallback would send to this
    reference first, else the longest within the usual length (``_within_bounds``), else
    the nearest to it. An audition example only: nothing else reads a line this way."""
    from fullcast.casting.resolve import candidates
    from fullcast.engine.plan import plan_chapter
    from fullcast.quality.text_check import LANGUAGE_MIN_WORDS

    language = context.language
    voice = listening.entry(name)[1]  # type: ignore[index]
    pool: list[tuple[int, Any, Segment, str]] = []  # (fallback rank, annotation, segment, why)
    for annotation in annotations:
        for segment in annotation.segments:
            if requested.get((annotation.chapter, segment.id)) != name:
                continue
            if segment.kind in ("break", "silent") or segment.ignore or not segment.family:
                continue
            keys = candidates(segment, listening.nuances)
            sent = [k for k in keys if voice.fallbacks.get(k) == key]
            why = (f"chosen because the fallback written in cast.json for {sent[0]} sends it "
                   "to this reference" if sent else "")  # fmt: skip
            rank = keys.index(sent[0]) if sent else len(keys) + 1
            pool.append((rank, annotation, segment, why))
    if not pool:
        return None
    best_rank = min(p[0] for p in pool)
    pool = [p for p in pool if p[0] == best_rank]
    least = f"{LANGUAGE_MIN_WORDS} words or more"
    length = {
        0: f"chosen as the longest line of this voice within one take, of {least}",
        1: "chosen as the shortest line of this voice (none fits in one take)",
        2: f"chosen as the longest line of this voice (none has {least})",
    }

    def order(item: tuple[int, Any, Segment, str]) -> tuple[int, int]:
        text = item[2].text.strip()
        if _within_bounds(text, language):
            return (0, -len(text))  # the longest within bounds
        if len(text) > language.max_chunk_chars:
            return (1, len(text))  # else the shortest over one take
        return (2, -len(text))  # else the longest under the words needed

    for item in sorted(pool, key=order):
        _rank, annotation, segment, why = item
        why = why or length[order(item)[0]]
        forced = dataclasses.replace(segment, ref=key)
        if not _castable(forced, listening, _Disk(listening.project.root)):
            return None  # the reference itself cannot be read: listed among the needs
        one = dataclasses.replace(annotation, segments=(forced,))
        try:
            takes = plan_chapter(one, context, merge=False).takes
        except FullcastError:
            continue
        if not takes:
            continue
        take = takes[0]
        return Example(
            voice=name, key=key, take=take, line=f"{annotation.chapter}/{segment.id}",
            text=take.original, lines=0, families=[segment.family], fallback=False,
            borrowed=segment.family + (f", {segment.register}" if segment.register else ""),
            why=why,
        )  # fmt: skip
    return None


def _labels_path(project: Any, volume: str) -> Path:
    return Path(project.root) / "build" / "private" / LABELS_FILE.format(volume=volume)


def voice_for_label(project: Any, volume: str | None, given: str) -> str:
    """The voice behind an anonymous name of an audition past ``read_up_to``, else ``given``."""
    if volume is None:
        return given
    try:
        labels = json.loads(_labels_path(project, volume).read_text(encoding="utf-8"))["labels"]
    except (OSError, ValueError, KeyError, TypeError):
        return given
    return labels.get(given, given) if isinstance(labels, dict) else given


def _previous(project: Any, volume: str) -> dict[str, Any]:
    """The anonymous names given by an earlier audition of ``volume`` (kept from run to run,
    so that a name never comes to mean another voice)."""
    try:
        data = json.loads(_labels_path(project, volume).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"labels": {}, "refs": {}}
    labels = data.get("labels") if isinstance(data.get("labels"), dict) else {}
    refs = data.get("refs") if isinstance(data.get("refs"), dict) else {}
    return {"labels": labels, "refs": refs}


def _free(prefix: str, taken: set[str]) -> str:
    n = 1
    while f"{prefix}-{n:02d}" in taken:
        n += 1
    return f"{prefix}-{n:02d}"


def _names(
    examples: list[Example], hidden: bool, previous: dict[str, Any] | None = None
) -> tuple[dict[str, str], dict[tuple, str]]:
    """Folder name of each voice and file stem of each (voice, key); past the boundary,
    anonymous names, those of ``previous`` reused."""
    previous = previous or {"labels": {}, "refs": {}}
    known = {voice: label for label, voice in previous["labels"].items()}
    folders: dict[str, str] = {}
    stems: dict[tuple, str] = {}
    used: set[str] = set(previous["labels"]) if hidden else set()
    for example in examples:
        voice = example.voice
        if example.via is not None:
            continue  # named after its reference's stem (``_sample_name``)
        if voice not in folders:
            if hidden:
                name = known.get(voice) or _free("voice", used)
            else:
                base, name, n = slug(voice), slug(voice), 2
                while name in used:
                    name, n = f"{base}-{n}", n + 1
            used.add(name)
            folders[voice] = name
        mine = {s for (v, _), s in stems.items() if v == voice}
        if hidden:
            earlier = previous["refs"].get(voice, {})
            mine |= set(earlier.values())
            stem = earlier.get(example.key) or _free("ref", mine)
        else:
            base, stem, n = slug(example.key), slug(example.key), 2
            while stem in mine:
                stem, n = f"{base}-{n}", n + 1
        stems[(voice, example.key)] = stem
    return folders, stems


def _sample_name(example: Example, stem: str, hidden: bool, number: int) -> str:
    """The example's file name: ``<stem>.example.wav``; for the example of a fallback
    ``<stem>.fallback-<from>.example.wav``, its key numbered past the boundary."""
    if example.via is None:
        return f"{stem}.example.wav"
    via = f"{number:02d}" if hidden else slug(example.via)
    return f"{stem}.fallback-{via}.example.wav"


def _copy(source: Path, target: Path) -> None:
    """Copy whole or not at all (an interrupted copy leaves no half WAV under the name)."""
    temporary = target.with_name(target.name + ".part")
    try:
        shutil.copyfile(source, temporary)
        # the page may be playing the file: Windows refuses the replace while it reads
        spoilers.replace_file(temporary, target)
    except BaseException:
        temporary.unlink(missing_ok=True)
        raise


def _current(project: Any, volume: str, record: Any, take: Any) -> Any:
    """The verdict of a stored take as the rule stands now (``quality.forced``); the stored
    one when the volume's settings or lexicon cannot be read."""
    from fullcast.quality.forced import Rejudge

    try:
        return Rejudge.for_project(project, volume).of_take(record, take) or record.verdict
    except (FullcastError, OSError, ValueError):
        return record.verdict


def _clear(folder: Path) -> None:
    """Remove the files an earlier audition wrote in a voice folder (and nothing else)."""
    if folder.is_dir():
        for path in folder.iterdir():
            if path.is_file() and path.name.endswith((".reference.wav", ".example.wav")):
                for attempt in range(10):  # held open for a moment by the page playing it
                    try:
                        path.unlink()
                        break
                    except PermissionError:
                        if attempt == 9:
                            raise
                        time.sleep(0.02 * (attempt + 1))


def approval_scope(cast: Cast, voice: str, volume: str) -> str | None:
    """Where the approval of what an audition of ``volume`` let you hear is recorded: the
    volume's block when it changes the recordings ``voice`` plays (or holds its approval),
    else the shared part (None). ``cast`` is the cast of that volume."""
    found = cast.voices.get(voice)
    if found is None:
        return None
    return volume if (found.block_changed or found.approved_in_block) else None


def approve_command(voice: str, volume: str | None) -> str:
    quoted = json.dumps(voice, ensure_ascii=False) if (" " in voice or '"' in voice) else voice
    return "fullcast cast approve " + quoted + (f" --volume {volume}" if volume else "")


def run_audition(
    project: Any,
    volume: str,
    voices: Iterable[str] = (),
    *,
    every: bool = False,
    out: Path | None = None,
    session: Any = None,
    fallbacks: bool = False,
) -> AuditionResult:
    """Make the audition folder of ``volume`` (module docstring)."""
    from fullcast.engine import cache
    from fullcast.engine.generate import Summary, make_takes

    plan = plan_audition(project, volume, voices, every=every, fallbacks=fallbacks)
    root = Path(project.root)
    folder = Path(out) if out is not None else root / "build" / "audition" / volume
    hidden = project.is_restricted(volume)
    result = AuditionResult(volume, folder, missing=plan.missing, hidden=hidden)
    previous = _previous(project, volume) if hidden else None
    if not plan.examples:
        _write_listing(project, result, {}, previous, {})
        return result
    summary = Summary()
    make_takes(
        project, volume, [e.take for e in plan.examples], plan_takes=plan.plan_takes,
        session=session, summary=summary, command="audition",
    )  # fmt: skip
    folders, stems = _names(plan.examples, hidden, previous)
    real = Cast.load(project, volume)
    for voice in folders:
        _clear(folder / folders[voice])
    numbers: dict[str, int] = {}  # fallback examples per voice, to number them when hidden
    for example in plan.examples:
        target = folder / folders[example.voice]
        target.mkdir(parents=True, exist_ok=True)
        stem = stems[(example.voice, example.key)]
        prepared = cache.prepared_reference(root, example.take.ref_sha)
        source = prepared if prepared.is_file() else root.joinpath(*example.take.ref.split("/"))
        reference = target / f"{stem}.reference.wav"
        _copy(source, reference)
        take = cache.take_audio(root, example.take.key)
        sample, score = None, None
        if example.via is not None:
            numbers[example.voice] = numbers.get(example.voice, 0) + 1
        if cache.is_made(root, example.take.key):
            name = _sample_name(example, stem, hidden, numbers.get(example.voice, 0))
            sample = target / name
            _copy(take, sample)
            record = read_take_record(take)
            if record is not None and record.verdict is not None:
                verdict = _current(project, volume, record, example.take)
                score = None if verdict.accepted else verdict.score
        else:
            result.failed += 1
        result.heard.append(Heard(example, reference, sample, prepared.is_file(), score))
        if sample is not None:  # only what was really made is heard
            record_audition(project, volume, example.voice, example.key, real)
    for voice in folders:
        # the approval that holds for what was heard: the volume's block when it changed
        # the recordings this voice plays, else the shared part
        result.commands[voice] = approve_command(voice, approval_scope(real, voice, volume))
    result.labels = {folders[v]: v for v in folders} if hidden else {}
    _write_listing(project, result, folders, previous, stems)
    return result


def listing_lines(result: AuditionResult, folders: dict[str, str]) -> list[str]:
    """What to listen to, voice by voice, then the approve commands (story text)."""
    lines: list[str] = []
    voice = None
    for heard in result.heard:
        example = heard.example
        if example.voice != voice:
            voice = example.voice
            lines.append(f"{folders[voice]}/  {voice}")
        how = "" if heard.prepared else " (the original file: not prepared yet)"
        said = "the take failed" if heard.sample is None else heard.sample.name
        if heard.score is not None:
            # a poor take says little about the voice: hear it knowing that
            said += f" (kept under the threshold: score {heard.score:.2f})"
        if example.via is not None:
            extra = f", through the fallback written in cast.json for {example.via}"
        elif example.fallback:
            extra = " (a fallback written in cast.json)"
        else:
            extra = ""
        lines.append(
            f"  {example.key}{extra}: {heard.reference.name}{how} | {said} | "
            f"{example.lines} line(s), {', '.join(example.families)} | {example.line}: "
            f"{example.text}"
        )
        if example.borrowed is not None:
            lines.append(
                f"    no line of {example.voice} reads with {example.key} in this volume: "
                f"this example is a line annotated {example.borrowed}, read with this "
                f"reference; {example.why}"
            )
    for need in result.missing:
        what = f"{need.kind} {need.voice or '-'}" + (f" [{need.key}]" if need.key else "")
        todo = need.hint or "add a reference (fullcast cast add) or write a fallback in cast.json"
        lines.append(f"missing: {what}: {need.count} line(s) left out; {todo}")
    names = sorted({h.example.voice for h in result.heard})
    lines += ["", "approve each voice once you have listened to it:"]
    lines += [f"  {result.commands.get(n) or approve_command(n, None)}" for n in names]
    return lines


def _write_listing(
    project: Any,
    result: AuditionResult,
    folders: dict[str, str],
    previous: dict[str, Any] | None,
    stems: dict[tuple, str],
) -> None:
    lines = listing_lines(result, folders)
    if result.hidden:
        previous = previous or {"labels": {}, "refs": {}}
        labels = {**previous["labels"], **result.labels}
        refs = {voice: dict(keys) for voice, keys in previous["refs"].items()}
        for (voice, key), stem in stems.items():
            refs.setdefault(voice, {})[key] = stem
        body = {"labels": labels, "refs": refs, "listing": lines}
        path = _labels_path(project, result.volume)
        atomic_write_text(path, json.dumps(body, ensure_ascii=False, indent=2) + "\n")
    else:
        result.folder.mkdir(parents=True, exist_ok=True)
        atomic_write_text(result.folder / LISTING, "\n".join(lines) + "\n")


def report(project: Any, result: AuditionResult) -> list[str]:
    """The lines ``fullcast audition`` prints (counts only past ``read_up_to``)."""
    folder = spoilers.public_path(project, result.folder)
    voices = len({h.example.voice for h in result.heard})
    head = (
        f"{result.volume}: {len(result.heard)} reference(s) and example(s) of {voices} voice(s) "
        f"in {folder}; {result.failed} example(s) failed; {len(result.missing)} need(s) left "
        "out (no example)"
    )
    if not result.heard and not result.missing:
        return [f"{result.volume}: nothing to listen to (every voice approved; --all to hear them)"]
    if result.hidden:
        where = spoilers.public_path(project, _labels_path(project, result.volume))
        return [
            head,
            f"past read_up_to: names are anonymous; the list and the approve commands are in "
            f"{where} (or approve by the folder name: fullcast cast approve voice-NN "
            f"--audition {result.volume})",
        ]
    folders = {h.example.voice: h.reference.parent.name for h in result.heard}
    return [head, *listing_lines(result, folders)]


def default_session() -> Any:
    """The worker session factory of the command (None: ``WorkerSession``)."""
    return None


def _run(args: Any) -> int:
    from fullcast.project import Project

    project = Project.load(args.project) if args.project else Project.find()
    voices = [v.strip() for v in (args.voices or "").split(",") if v.strip()]
    result = run_audition(
        project, args.volume, voices, every=args.all,
        out=Path(args.out) if args.out else None, session=default_session(),
        fallbacks=args.fallbacks,
    )  # fmt: skip
    for line in report(project, result):
        print(line)
    return 1 if result.failed else 0


def register(subparsers: Any) -> None:
    """Register ``fullcast audition``."""
    parser = subparsers.add_parser(
        "audition", help="hear the voices of a volume (references and one example each)"
    )
    parser.add_argument("volume", help="a volume such as vol03")
    parser.add_argument("--all", action="store_true", help="every voice, approved ones too")
    parser.add_argument("--voices", help="only these voices, comma-separated")
    parser.add_argument(
        "--fallbacks",
        action="store_true",
        help="also one example of each fallback written in cast.json that the lines use",
    )
    parser.add_argument("--out", help="folder to write (default: build/audition/<vol>)")
    parser.add_argument("--project", help="project folder (default: search upwards from here)")
    parser.set_defaults(handler=_run)
