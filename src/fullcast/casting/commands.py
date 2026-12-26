"""``fullcast cast check <vol>`` and ``fullcast cast show [voice]``.

Voice names and reference file names are story information. ``check`` passes them through
``spoilers.redact``. ``show`` prints a voice only when it is known to the reader: no
``read_up_to`` set, the narrator, or a voice that reads a line of a volume already read.
"""

from __future__ import annotations

import argparse
import json
import re
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from fullcast import filememo, spoilers
from fullcast.annotation.model import NARRATOR, Annotation, Segment, load_annotation
from fullcast.casting.cast import Cast, check_cast_file
from fullcast.casting.cast_file import Voice
from fullcast.casting.errors import CastingError
from fullcast.casting.needs import KINDS, Need, fallback_lines, missing_needs, readable
from fullcast.project import Project
from fullcast.spoilers import volume_number


def _project(args: argparse.Namespace) -> Project:
    project = Project.load(args.project) if args.project else Project.find()
    if getattr(args, "volume", None) is not None:
        project.volume_settings(args.volume)  # "3" for "vol03": refused in one line
    return project


def _annotation_paths(project: Project, volume: str) -> list[Path]:
    project.volume_settings(volume)  # validates the name
    folder = project.annotations_dir / volume
    from fullcast.text.chapters import volume_chapters

    paths = [folder / f"{name}.json" for name in volume_chapters(project, volume)]
    return [p for p in paths if p.is_file()]


def volume_annotations(project: Project, volume: str) -> list[Annotation]:
    """Final annotations of ``volume`` (``annotations/<vol>/<number>.json``), in order."""
    return [load_annotation(p) for p in _annotation_paths(project, volume)]


def annotated_names(project: Project, volume: str) -> dict[str, bool]:
    """Who the annotations of ``volume`` name (``narrator`` or a character), and whether one of
    their lines at least is read: a volume has thousands of lines and a few dozen names. Kept
    by chapter in the page's server (``filememo``)."""

    def names_of(path: Path) -> dict[str, bool]:
        found: dict[str, bool] = {}
        for segment in load_annotation(path).segments:
            if segment.voice:
                read = segment.kind not in ("break", "silent") and not segment.ignore
                found[segment.voice] = found.get(segment.voice, False) or read
        return found

    out: dict[str, bool] = {}
    for path in _annotation_paths(project, volume):
        chapter = filememo.read("annotated names", path, lambda path=path: names_of(path))
        for name, read in chapter.items():
            out[name] = out.get(name, False) or read
    return out


def describe_need(need: Need) -> str:
    who = need.voice or "-"
    what = f"{need.kind} {who}" + (f" [{need.key}]" if need.key else "")
    text = f"{what}: {need.count} line(s), e.g. {', '.join(need.segment_ids)}"
    if need.examples:
        text += " | " + " | ".join(need.examples)
    if need.path:
        text += f" | file: {need.path}"
    return text + (f" ({need.hint})" if need.hint else "")


@dataclass(frozen=True)
class CastCheck:
    """What ``cast check`` finds for one volume. ``strays``: exception blocks of cast.json
    for a volume with no text or annotations folder (a typo in the volume name)."""

    needs: list[Need]
    fallbacks: Counter[str]
    strays: list[str]


def check_volume_cast(
    project: Project,
    volume: str,
    annotations: list[Annotation],
    reads: Callable[[Segment], bool] | None = None,
    cast: Cast | None = None,
) -> CastCheck:
    """The voice part of the checks before generation, shared by ``fullcast cast check`` and
    ``fullcast check``. Raises ``CastingError`` for a malformed casting file. ``reads``: as
    ``needs.missing_needs``; ``cast``: the volume's, when the caller has it."""
    blocks = check_cast_file(project)  # every volume's block, errors hidden past the boundary
    cast = cast or Cast.load(project, volume)
    have = {volume_number(v) for v in project.volumes()}
    reads = reads or readable(cast, annotations)
    return CastCheck(
        needs=missing_needs(annotations, cast, reads),
        fallbacks=fallback_lines(annotations, cast, reads),
        strays=[b for b in blocks if volume_number(b) not in have],
    )


def _run_check(args: argparse.Namespace) -> int:
    project = _project(args)
    annotations = volume_annotations(project, args.volume)
    if not annotations:
        raise CastingError(
            "no annotation in {folder}", folder=project.annotations_dir / args.volume
        )
    result = check_volume_cast(project, args.volume, annotations)
    needs, strays = result.needs, result.strays
    if strays:  # names checked as vol<number> when the file was read: no story text
        print(
            f"warning: {len(strays)} exception block(s) for a volume with no text or "
            f"annotations: {', '.join(strays)}"
        )
    kinds = Counter()
    for need in needs:
        kinds[need.kind] += need.count
    details = {f"{n + 1:03d}": describe_need(need) for n, need in enumerate(needs)}
    print(
        spoilers.redact(
            project,
            args.volume,
            "{volume}: {needs} need(s) over {lines} line(s) ("
            + ", ".join(f"{kind} {{{kind}}}" for kind in KINDS)
            + ")",
            details or None,
            volume=Path(args.volume),
            needs=len(needs),
            lines=sum(kinds.values()),
            **{kind: kinds[kind] for kind in KINDS},
        )
    )
    fallbacks = result.fallbacks
    print(
        spoilers.redact(
            project,
            args.volume,
            "{volume}: {lines} line(s) use a written fallback",
            {voice: count for voice, count in sorted(fallbacks.items())} or None,
            volume=Path(args.volume),
            lines=sum(fallbacks.values()),
        )
    )
    from fullcast.casting.ref_check import reference_findings

    found = reference_findings(project, annotations, Cast.load(project, args.volume))
    errors = sum(1 for f in found if f.level == "error")
    print(
        spoilers.redact(
            project,
            args.volume,
            "{volume}: references: {errors} problem(s), {warnings} warning(s)",
            {
                f"{n + 1:03d}": f"{f.level} {f.finding.code}: {f.voice} [{f.key}] {f.path}: "
                f"{f.finding.message}"
                for n, f in enumerate(found)
            }
            or None,
            volume=Path(args.volume),
            errors=errors,
            warnings=len(found) - errors,
        )
    )
    if args.similar:
        _print_similar(project, args.volume, annotations)
    return 1 if needs or errors else 0


def _describe_pair(project: Project, pair: Any) -> str:
    lines = [f"{pair.first} / {pair.second}: similarity {pair.similarity:.3f}"]
    for ref in pair.refs:
        other = pair.second if ref.voice == pair.first else pair.first
        lines.append(
            f"{ref.voice} {spoilers.public_path(project, ref.path)}: "
            f"{ref.voice} {ref.own:.3f}, {other} {ref.other:.3f}"
            + (f" (nearer {other})" if ref.misplaced else "")
        )
    return "\n    ".join(lines)


def _print_similar(project: Project, volume: str, annotations: list[Annotation]) -> None:
    """``cast check --similar``: warnings only. For a volume read, a pair with a voice that may
    not be named (``showable_voices``) is counted, its names kept in ``build/private/``."""
    from fullcast.casting import prepare
    from fullcast.casting.similar import similar_voices

    cast = Cast.load(project, volume)
    session = prepare.default_session()
    found = similar_voices(project, volume, cast, annotations, session=session)
    if not found.speaking:
        print(
            f"{volume}: similar voices: no annotated line is read with a voice of the cast, "
            "nothing compared"
        )
        return
    showable = showable_voices(project)

    def details(shown: bool) -> dict[str, str]:
        def kept(*names: str) -> bool:
            voices = [voice for name in names for voice in found.members[name]]
            return (showable is None or showable.issuperset(voices)) == shown

        out = {
            f"{n + 1:03d}": _describe_pair(project, pair)
            for n, pair in enumerate(found.pairs)
            if kept(pair.first, pair.second)
        }
        left = [
            f"{voice} {spoilers.public_path(project, path)}"
            for voice, path in found.left_out
            if kept(voice)
        ]
        return out | ({"left out": ", ".join(left)} if left else {})

    print(
        spoilers.redact(
            project,
            volume,
            "{volume}: similar voices: {pairs} warning(s): pair(s) of voices whose centres are "
            "more similar than {limit}, of {voices} voice(s) compared, {shared} of them sharing "
            "their recordings with another; {left} reference(s) missing or unreadable, left out",
            details(True) or None,
            volume=Path(volume),
            pairs=len(found.pairs),
            limit=project.volume_settings(volume).similar_voices,
            voices=found.compared,
            shared=found.shared,
            left=len(found.left_out),
        )
    )
    if hidden := details(False):
        where = spoilers.write_private(project, volume, hidden)
        print(f"some of these name voices not met yet [details: {where}]")


def _visible_voices(project: Project, volume: str | None, cast: Cast) -> set[str] | None:
    """Voices that may be named on screen; None means all of them."""
    if project.read_up_to is None:
        return None
    if volume is not None and project.is_restricted(volume):
        return set()
    seen = {NARRATOR}
    for name in project.volumes():
        if project.is_restricted(name):
            continue
        known = Cast(project=project, volume=name, characters=cast.characters)
        seen.update(v for n in annotated_names(project, name) if (v := known.voice_name(n)))
    lenders = {cast.voices[v].same_as for v in seen if v in cast.voices}
    return seen | {v for v in lenders if v}


def shown_voices(project: Project) -> set[str] | None:
    """The voices ``fullcast cast show`` without a volume would name; None without a reading
    boundary (every voice may be named); empty when ``cast.json`` is missing."""
    if project.read_up_to is None:
        return None
    cast = Cast.load(project, None)
    visible = _visible_voices(project, None, cast)
    return {name for name in cast.voices if visible is None or name in visible}


def showable_voices(project: Project) -> set[str] | None:
    """The voices that may be named on screen, whether ``cast.json`` holds them yet or not: the
    narrator, every voice the annotations of a volume read name, and the voices they borrow.
    It holds every voice ``shown_voices`` gives, and the new voices of the volumes read (the
    normal state before their first ``cast add``). None without a reading boundary. The one
    rule for a hidden proposal (``scout.proposals.is_hidden_proposal``) and for
    ``cast add-many`` without ``--volume``."""
    if project.read_up_to is None:
        return None
    cast = Cast.load(project, None)
    seen = {NARRATOR}
    for name in project.volumes():
        if project.is_restricted(name):
            continue
        known = Cast(project=project, volume=name, characters=cast.characters)
        for annotation in volume_annotations(project, name):
            for segment in annotation.segments:
                if segment.voice:  # the name annotated, and the voice that reads it
                    seen.add(segment.voice)
                    if voice := known.voice_name(segment.voice):
                        seen.add(voice)
    lenders = {cast.voices[v].same_as for v in seen if v in cast.voices}
    return seen | {v for v in lenders if v}


def _voice_lines(name: str, voice: Voice) -> list[str]:
    marks = [
        word
        for word, on in (
            ("approved", voice.approved),
            ("timbre only", voice.timbre_only),
            (f"lora {voice.lora}", voice.lora),
            (f"same as {voice.same_as}", voice.same_as),
        )
        if on
    ]
    lines = [f"{name}" + (f": {', '.join(marks)}" if marks else "")]
    lines += [f"  {key}\t{path}" for key, path in sorted(voice.refs.items())]
    lines += [f"  fallback {k} -> {v}" for k, v in sorted(voice.fallbacks.items())]
    return lines


def _run_show(args: argparse.Namespace) -> int:
    project = _project(args)
    cast = Cast.load(project, args.volume)
    visible = _visible_voices(project, args.volume, cast)
    names = sorted(cast.voices)
    if args.volume is not None and visible == set():
        listing = {n: "\n".join(_voice_lines(n, cast.voices[n])) for n in names}
        print(
            spoilers.redact(
                project,
                args.volume,
                "{volume}: {count} voice(s), past read_up_to",
                listing or None,
                volume=Path(args.volume),
                count=len(names),
            )
        )
        return 0
    shown = [n for n in names if visible is None or n in visible]
    if args.voice is not None:
        if args.voice not in shown:
            raise CastingError("no such voice in cast.json, or it is hidden past read_up_to")
        shown = [args.voice]
    for name in shown:
        print("\n".join(_voice_lines(name, cast.voices[name])))
    if args.voice is None:
        print(
            spoilers.format_message(
                project,
                "{count} voice(s) shown, {hidden} voice(s) hidden past read_up_to",
                dict(count=len(shown), hidden=len(names) - len(shown)),
            )
        )
    return 0


# What the checks of cast add cannot see (measured on the real try of the tool:
# skills/reference/casting.md)
LIMITS = (
    "not checked: a second voice speaking briefly or in both halves (the halves check only "
    "warns), music or noise under the voice, echo, a word cut where the sound is already "
    "down to the room tone (a quiet consonant that Whisper still writes whole); listen to "
    "the end of the reference before approving it"
)


def _sidecar_note(project: Project, volume: str | None, audio: Path) -> str | None:
    """A transcript next to the recording is proposed, never taken silently."""
    beside = audio.with_suffix(".txt")
    if not beside.is_file():
        return None
    message = (
        "note: a transcript lies next to the recording; it was not used (the words heard "
        "were written). To have it checked against the audio and written as it is, add the "
        "reference again with --text-file"
    )
    if volume is None:  # shown as the rest of the add's output is
        return f"{message}: {beside}"
    return spoilers.redact(project, volume, message, {"transcript found": str(beside)})


def _run_add(args: argparse.Namespace) -> int:
    from fullcast.casting import prepare

    project = _project(args)
    text = args.text
    if args.text_file is not None:
        text = prepare.read_text_file(Path(args.text_file))
    result = prepare.add_reference(
        project, args.voice, args.key, Path(args.audio), start=args.start, end=args.end,
        whole=args.as_is, volume=args.volume, target=args.file,
        session=prepare.default_session(), text=text,
    )  # fmt: skip
    state = "replaced: listen to it again" if result.replaced else "new"
    details: dict[str, Any] = {}
    if result.text is not None:
        details["text"] = result.text
        details["transcript"] = (
            "given, and verified against the words heard" if result.given else "heard (Whisper)"
        )
    for warning in result.warnings:
        details[f"warning {warning.code}"] = warning.message
    where = result.path.relative_to(project.root).as_posix()
    message = (
        f"reference written: {result.seconds:.2f} s, from {result.source_start:.2f} s to "
        f"{result.source_end:.2f} s of the recording ({state})"
    )
    if args.volume is not None or project.read_up_to is not None:
        # the file name holds the voice's name: a detail, hidden past read_up_to
        print(spoilers.redact(project, args.volume, message, {"file": where, **details}))
    else:
        print("\n".join([f"{where}: {message}"] + [f"  {k}: {v}" for k, v in details.items()]))
    if result.leftovers:
        print(spoilers.redact(
            project, args.volume,
            "note: the reference is written, but {count} file(s) it replaced, kept aside as "
            "<name>.old, could not be removed: remove them by hand. " + prepare.KEPT_COPY_RULE,
            {"files": ", ".join(result.leftovers)}, count=len(result.leftovers),
        ))  # fmt: skip
    if text is None and (note := _sidecar_note(project, args.volume, Path(args.audio))):
        print(note)
    print(LIMITS)
    volume = args.volume or "<vol>"
    print(
        f"next: listen with `fullcast audition {volume}`, then approve the voice with "
        "`fullcast cast approve <voice>`" + (f" --volume {args.volume}" if args.volume else "")
    )
    return 0


def _batch_line(project: Project, row: Any, outcome: Any, hidden: bool) -> str:
    """One row of the summary of ``cast add-many``: what was written, or why it was not."""
    from fullcast.casting import prepare

    who = f"{row.voice} [{row.key}] (line {row.line})"
    if isinstance(outcome, prepare.AddResult):
        where = outcome.path.relative_to(project.root).as_posix()
        state = "replaced: listen to it again" if outcome.replaced else "new"
        line = f"written: {row.voice} [{row.key}]: {where}, {outcome.seconds:.2f} s ({state})"
        if outcome.parts:
            line += f"; {outcome.parts} part(s) joined"
        if outcome.text is not None:
            line += "; transcript " + ("given and verified" if outcome.given else "heard")
        if outcome.warnings:
            line += "; warnings: " + ", ".join(w.code for w in outcome.warnings)
        if outcome.leftovers:
            line += "; copies kept aside not removed: " + ", ".join(outcome.leftovers)
        beside = row.recording.with_suffix(".txt")
        if outcome.text is not None and not outcome.given and beside.is_file():
            line += "; a transcript next to the recording was not used (text_file column)"
        return line
    if hidden or outcome.project is None:
        reason = str(outcome)  # the details go with the rest, into build/private/
        if hidden and outcome.details:
            reason += f" | {json.dumps(outcome.details, ensure_ascii=False, default=str)}"
    else:
        reason = outcome.render()
    return f"refused: {who}: {reason}"


def _run_add_many(args: argparse.Namespace) -> int:
    from fullcast.casting import prepare

    project = _project(args)

    def settings() -> Any:
        from fullcast.media.config import load_config

        return load_config(project).reference

    rows = prepare.read_table(Path(args.table), settings=settings)
    if args.volume is None and _hidden_table(project, Path(args.table), rows):
        # before any work, and without a name: the voice belongs to a volume not read yet
        raise CastingError(
            "this table is for a volume past read_up_to: nothing written; run it again "
            "with --volume <vol>, the volume its proposal was made for"
        )
    voices = {row.voice for row in rows}
    # a voice not showable (a hidden proposal for a volume read): its output stays private
    masked = args.volume is not None and bool(voices - (showable_voices(project) or voices))
    references = prepare.group_rows(rows)  # a reference made of parts counts as one
    unit = "reference(s)" if any(r.composite for r in references) else "row(s)"
    results: list[Any] = []
    try:
        prepare.add_references(
            project, rows, volume=args.volume, session=prepare.default_session(), into=results
        )
    except BaseException:
        # a stop, a worker failure or an add not undone ends the batch: what was done is told
        _print_batch(project, args.volume, results, f"stopped after {len(results)} {unit} "
                     f"of {len(references)}: ", masked)  # fmt: skip
        raise
    written = _print_batch(project, args.volume, results, masked=masked)
    print(LIMITS)
    volume = args.volume or "<vol>"
    print(
        f"next: listen with `fullcast audition {volume}`, then approve each voice with "
        "`fullcast cast approve <voice>`" + (f" --volume {args.volume}" if args.volume else "")
    )
    return 0 if written == len(results) else 1


# the table scout table writes for a hidden proposal: the name of the proposal in the store
HIDDEN_TABLE = re.compile(r"prop-\d{4,}")


def _hidden_table(project: Project, table: Path, rows: Any) -> bool:
    """Whether a table run without ``--volume`` would name, or put in the shared part, a voice
    of a volume not read yet. The table of a proposal of the store (``prop-NNNN.tsv``): when
    that proposal is for a volume past ``read_up_to``, or for no volume and a voice that is not
    showable. Any table: a row whose voice is not showable (``showable_voices``) and is known
    only by a volume past ``read_up_to`` (its block of cast.json, or its annotations). A new
    voice, known by no volume, is not judged. Never with no boundary, nor when no volume past
    ``read_up_to`` exists; an annotation of such a volume that cannot be read leaves its
    voices in doubt, which refuses (no error that would cite its path)."""
    from fullcast.spoilers import FullcastError

    if project.read_up_to is None:
        return False
    wanted = {row.voice for row in rows}
    if HIDDEN_TABLE.fullmatch(table.stem):
        from fullcast.scout.proposals import load_proposal, store_proposals_dir

        stored = store_proposals_dir(project) / f"{table.stem}.json"
        if stored.is_file():
            try:
                proposal = load_proposal(stored)
            except FullcastError:
                return True  # in doubt: refused
            if proposal.volume is not None and project.is_restricted(proposal.volume):
                return True
            wanted |= {proposal.voice}  # for a volume read, hidden only if not showable
    try:
        raw = json.loads((project.root / "cast.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raw = {}
    blocks = raw.get("volumes", {}) if isinstance(raw, dict) else {}
    hidden_blocks = {n: b for n, b in blocks.items() if project.is_restricted(n)}
    hidden_volumes = [n for n in project.volumes() if project.is_restricted(n)]
    if not hidden_blocks and not hidden_volumes:
        return False  # nothing past read_up_to: no voice of it to show
    wanted -= showable_voices(project) or set()
    if not wanted:
        return False
    hidden: set[str] = set()
    for block in hidden_blocks.values():
        hidden |= set(block) if isinstance(block, dict) else set()
    cast = Cast.load(project, None)
    for name in hidden_volumes:
        if not wanted - hidden:
            break
        known = Cast(project=project, volume=name, characters=cast.characters)
        try:
            annotations = volume_annotations(project, name)
        except (FullcastError, OSError, ValueError):
            return True  # a voice of this volume in doubt: refused, its path never shown
        for annotation in annotations:
            for segment in annotation.segments:
                if segment.voice:
                    hidden.add(segment.voice)
                    if voice := known.voice_name(segment.voice):
                        hidden.add(voice)
    return bool(wanted & hidden)


def _print_batch(project: Project, volume: str | None, results: list[Any], lead: str = "",
                 masked: bool = False) -> int:  # fmt: skip
    """The summary of ``cast add-many``, one line per reference (a reference made of parts
    counts as one); returns the number of references written."""
    from fullcast.casting import prepare

    written = sum(isinstance(outcome, prepare.AddResult) for _, outcome in results)
    message = f"{lead}{written} written, {len(results) - written} refused"
    hidden = volume is not None
    lines = [_batch_line(project, row, outcome, hidden) for row, outcome in results]
    if hidden:
        # voice names and file names are story information: details, hidden past read_up_to
        details = {f"{n + 1:03d}": line for n, line in enumerate(lines)} or None
        if masked:  # a voice not showable: as for a hidden volume, whatever the volume
            where = spoilers.write_private(project, volume, {"message": message, **(details or {})})
            print(f"{message} [details: {where}]")
        else:
            print(spoilers.redact(project, volume, message, details))
    else:
        print("\n".join([message] + [f"  {line}" for line in lines]))
    return written


def _run_approve(args: argparse.Namespace) -> int:
    from fullcast.casting import approval, audition

    project = _project(args)
    volume = args.volume
    if args.audition is not None:
        project.volume_settings(args.audition)  # validates the name
        name = audition.voice_for_label(project, args.audition, args.voice)
        if volume is None:
            # what that audition let you hear: the volume's block when it changes the
            # recordings of the voice, else the shared part (as its listing says)
            cast = Cast.load(project, args.audition)
            volume = audition.approval_scope(cast, name, args.audition)
    else:
        name = args.voice
    done = approval.approve_voice(project, name, volume)
    part = f"the block of {volume}" if volume else "the shared part"
    details: dict[str, Any] = {"voice": name, "references": ", ".join(done.keys)}
    if done.unheard:
        details["not listened to"] = ", ".join(f"{k} ({why})" for k, why in done.unheard)
    if done.blocks_to_approve:
        named, past = approval.blocks_shown(project, done.blocks_to_approve)
        said = ", ".join(named) + (f"{', ' if named else ''}{past} more past read_up_to" if past
                                   else "")  # fmt: skip
        details["approve it there too with --volume"] = said
    message = (
        f"approved on {done.date} in {part}: {len(done.keys)} reference(s), "
        f"{len(done.unheard)} not listened to in their current content, "
        f"{len(done.blocks_to_approve)} volume block(s) changing its recordings"
    )
    if volume is not None:
        hidden = project.is_restricted(volume)
    elif args.audition is not None and project.is_restricted(args.audition):
        hidden = True  # a voice heard in a volume past read_up_to: never named
    else:
        visible = _visible_voices(project, None, Cast.load(project, None))
        hidden = visible is not None and name not in visible
    if hidden:
        where = spoilers.write_private(project, volume, {"message": message, **details})
        print(f"{message} [details: {where}]")
    else:
        print("\n".join([message] + [f"  {k}: {v}" for k, v in details.items()]))
    return 0


def _run_train(args: argparse.Namespace) -> int:
    """Counts, setting names and paths only: nothing of the set's clips is said."""
    from fullcast.casting import lora_train, prepare

    project = _project(args)
    dataset = Path(args.dataset) if args.dataset else None
    # at a stop or a failure, train says the step reached and the resumes before raising
    run = lora_train.train(project, args.voice, dataset=dataset, session=prepare.default_session())
    for line in lora_train.summary(project, run):
        print(line)
    hidden = run.volume is not None and project.is_restricted(run.volume)
    voice = "<voice>" if hidden else args.voice  # never named for a volume past read_up_to
    print(f"next: fullcast cast compare-lora {voice} {run.volume or '<vol>'}")
    return 0


def _run_compare_lora(args: argparse.Namespace) -> int:
    """Numbers, measure names, point labels and paths; the voice and the request are named
    only for a volume read (the voice was given on the command line)."""
    from fullcast.casting import lora_compare, lora_train, prepare

    project = _project(args)
    path = lora_compare.compare(
        project, args.voice, args.volume, run=Path(args.run) if args.run else None,
        lines=args.lines, session=prepare.default_session(),
    )  # fmt: skip
    data = json.loads(path.read_text(encoding="utf-8"))
    hidden = project.is_restricted(args.volume)
    who = "" if hidden else f"{args.voice}, "
    print(f"{who}{args.volume}: {len(data['lines'])} line(s), seeds "
          f"{', '.join(str(s) for s in data['seeds'])}, {data['failed_lines']} line(s) left "
          "out (a take failed)")  # fmt: skip
    for line in lora_train.summary(project, lora_train.read_run(path.parent)):
        print(f"run compared: {line}")
    if data.get("skipped_points"):
        print(f"{data['skipped_points']} kept point(s) of the run left out: their folder is "
              "missing")  # fmt: skip
    names = lora_compare.MEASURES
    print("noise (base, two seeds): " + ", ".join(f"{m} {data['noise'][m]}" for m in names))
    for variant in data["variants"]:
        means = ", ".join(f"{m} {variant['means'][m]}" for m in names)
        print(f"{variant['label']}: {means}")
        if variant["label"] == lora_compare.BASE:
            continue
        for m in names:
            said = data["verdicts"].get(variant["label"], {}).get(m)
            if said is None:
                continue
            gap = data["deltas"][variant["label"]][m]
            line = f"  {m}: {said} (gap {gap:+}, noise {data['noise'][m]})"
            if said == "within_noise":
                line += ": the gap is under the noise of the measure, it proves nothing"
            print(line)
    print(f"written: {path.relative_to(project.root).as_posix()}")
    if data["request"] is None:
        print(f"no listening request: {args.volume} is past read_up_to (measures only)")
        print("next: adopt a point only once its volume is read and heard, with "
              "fullcast cast set-lora")  # fmt: skip
    else:
        print(f"listening request (blind): {data['request']}")
        print(f"next: listen to request {data['request']} in the page, then fullcast cast "
              f"set-lora {args.voice} <point folder>")  # fmt: skip
    return 0


def _run_set_lora(args: argparse.Namespace) -> int:
    """The LoRA folder and the part of cast.json; the voice is named only when it may be."""
    from fullcast.casting import lora_compare

    project = _project(args)
    folder = None
    if args.folder != "none":
        given = Path(args.folder)
        folder = given if given.is_absolute() else Path(project.root) / given
    changed = lora_compare.set_lora(project, args.voice, folder, args.volume)
    if args.volume is not None:
        hidden = project.is_restricted(args.volume)
    else:
        visible = _visible_voices(project, None, Cast.load(project, None))
        hidden = visible is not None and args.voice not in visible
    voice = "<voice>" if hidden else args.voice
    part = f"the block of {args.volume}" if args.volume else "the shared part"
    what = "no LoRA" if folder is None else lora_compare._rel(project, folder)
    if not changed:
        print(f"unchanged: {voice} already plays {what} in {part}")
        return 0
    print(f"{voice} plays {what} in {part}; its approval there is withdrawn")
    print(f"next: listen again with fullcast audition, then fullcast cast approve {voice}"
          + (f" --volume {args.volume}" if args.volume else ""))  # fmt: skip
    return 0


def register(subparsers: Any) -> None:
    """Register ``fullcast cast``."""
    parser = subparsers.add_parser("cast", help="check or show the voices and their references")
    steps = parser.add_subparsers(dest="step", metavar="<step>", required=True)
    add = steps.add_parser(
        "add", help="make a reference of a voice from a recording (cut, transcribed, checked)"
    )
    add.add_argument("voice", help="the voice of cast.json (created when new)")
    add.add_argument("key", help="the reference key: an emotion, a nuance or register:<name>")
    add.add_argument("audio", help="the recording (any format the engine image reads)")
    add.add_argument("--from", dest="start", type=float, help="start of the window, in seconds")
    add.add_argument("--to", dest="end", type=float, help="end of the window, in seconds")
    add.add_argument(
        "--as-is", action="store_true", help="keep the file whole (refused unless it ends cleanly)"
    )
    add.add_argument("--volume", help="write the reference in this volume's block")
    add.add_argument("--file", help="where to write it, relative to the project")
    known = add.add_mutually_exclusive_group()
    known.add_argument(
        "--text", help="the transcript, known (checked against the words heard, written as given)"
    )
    known.add_argument("--text-file", help="the same, read from a UTF-8 text file")
    add.set_defaults(handler=_run_add)
    many = steps.add_parser(
        "add-many",
        help="add the references of a table in one worker session, each as cast add would",
    )
    many.add_argument(
        "table",
        help="UTF-8, tab-separated, a header row: voice, key, recording, and as needed from, "
        "to, as_is, file, text, text_file, part, gap, timbre_only (paths relative to the "
        "table; rows sharing a voice and key, each with a part, make one reference of "
        "several parts)",
    )
    many.add_argument("--volume", help="write every reference in this volume's block")
    many.set_defaults(handler=_run_add_many)
    approve = steps.add_parser(
        "approve", help="approve a voice you listened to (records the date and the content)"
    )
    approve.add_argument(
        "voice", help="the voice, or its anonymous name (voice-03) from an audition past read_up_to"
    )
    approve.add_argument("--volume", help="approve it in this volume's block")
    approve.add_argument(
        "--audition", metavar="VOLUME", help="read an anonymous voice name from this audition"
    )
    approve.set_defaults(handler=_run_approve)
    check = steps.add_parser("check", help="what a volume still needs before generation")
    check.add_argument("volume", help="a volume such as vol03")
    check.add_argument(
        "--similar",
        action="store_true",
        help="also warn of the voices of the cast too close to each other (runs the worker)",
    )
    check.set_defaults(handler=_run_check)
    show = steps.add_parser("show", help="the voices of cast.json and their references")
    show.add_argument("voice", nargs="?", help="one voice only")
    show.add_argument("--volume", help="with the exceptions of this volume")
    show.set_defaults(handler=_run_show)
    train = steps.add_parser(
        "train", help="train a LoRA of a voice on its training set (resumed where it stopped)"
    )
    train.add_argument("voice", help="the voice of the training set")
    train.add_argument(
        "--dataset", help="the dataset/ folder of a set (default: voices/<voice>/lora/dataset)"
    )
    train.set_defaults(handler=_run_train)
    compare_lora = steps.add_parser(
        "compare-lora",
        help="compare a voice without its LoRA and with each point of a run (measures, "
        "blind listening)",
    )
    compare_lora.add_argument("voice", help="the voice of the run")
    compare_lora.add_argument("volume", help="the volume whose lines are read, such as vol03")
    compare_lora.add_argument(
        "--run", help="the run folder (default: the voice's last finished run)"
    )
    compare_lora.add_argument(
        "--lines", type=int, help="how many lines (default: [lora] compare_lines)"
    )
    compare_lora.set_defaults(handler=_run_compare_lora)
    set_lora = steps.add_parser(
        "set-lora",
        help="play a voice with a LoRA folder, or with none (a point trained here only once "
        "compared); withdraws its approval",
    )
    set_lora.add_argument("voice", help="the voice of cast.json")
    set_lora.add_argument(
        "folder", help="the LoRA folder (relative to the project, or absolute), or none"
    )
    set_lora.add_argument("--volume", help="write it in this volume's block")
    set_lora.set_defaults(handler=_run_set_lora)
    for step in (add, many, approve, check, show, train, compare_lora, set_lora):
        step.add_argument("--project", help="project folder (default: search upwards from here)")
