"""``fullcast cast check <vol>`` and ``fullcast cast show [voice]``.

Voice names and reference file names are story information. ``check`` passes them through
``spoilers.redact``. ``show`` prints a voice only when it is known to the reader: no
``read_up_to`` set, the narrator, or a voice that reads a line of a volume already read.
"""

from __future__ import annotations

import argparse
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from fullcast import spoilers
from fullcast.annotation.model import NARRATOR, Annotation, load_annotation
from fullcast.casting.cast import Cast, check_cast_file
from fullcast.casting.cast_file import Voice
from fullcast.casting.errors import CastingError
from fullcast.casting.needs import KINDS, Need, fallback_lines, missing_needs
from fullcast.project import Project
from fullcast.spoilers import volume_number


def _project(args: argparse.Namespace) -> Project:
    return Project.load(args.project) if args.project else Project.find()


def volume_annotations(project: Project, volume: str) -> list[Annotation]:
    """Final annotations of ``volume`` (``annotations/<vol>/<number>.json``), in order."""
    project.volume_settings(volume)  # validates the name
    folder = project.annotations_dir / volume
    paths = sorted(folder.glob("*.json")) if folder.is_dir() else []
    return [load_annotation(p) for p in paths if p.stem.isdigit()]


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


def check_volume_cast(project: Project, volume: str, annotations: list[Annotation]) -> CastCheck:
    """The voice part of the checks before generation, shared by ``fullcast cast check`` and
    ``fullcast check``. Raises ``CastingError`` for a malformed casting file."""
    blocks = check_cast_file(project)  # every volume's block, errors hidden past the boundary
    cast = Cast.load(project, volume)
    have = {volume_number(v) for v in project.volumes()}
    return CastCheck(
        needs=missing_needs(annotations, cast),
        fallbacks=fallback_lines(annotations, cast),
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
    return 1 if needs else 0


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
        for annotation in volume_annotations(project, name):
            seen.update(
                v for s in annotation.segments if s.voice and (v := known.voice_name(s.voice))
            )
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


def register(subparsers: Any) -> None:
    """Register ``fullcast cast``."""
    parser = subparsers.add_parser("cast", help="check or show the voices and their references")
    steps = parser.add_subparsers(dest="step", metavar="<step>", required=True)
    check = steps.add_parser("check", help="what a volume still needs before generation")
    check.add_argument("volume", help="a volume such as vol03")
    check.set_defaults(handler=_run_check)
    show = steps.add_parser("show", help="the voices of cast.json and their references")
    show.add_argument("voice", nargs="?", help="one voice only")
    show.add_argument("--volume", help="with the exceptions of this volume")
    show.set_defaults(handler=_run_show)
    for step in (check, show):
        step.add_argument("--project", help="project folder (default: search upwards from here)")
