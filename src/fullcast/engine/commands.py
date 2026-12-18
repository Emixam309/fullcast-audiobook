"""``fullcast plan <vol> [chapter]``: what generation would do, in numbers (for debugging).

Counts only: takes, distinct takes, characters, by step count, already made, estimated
minutes. Counts by voice name the voices, which is story information: they go through
``spoilers.redact`` (hidden in ``build/private/`` past ``read_up_to``).
"""

from __future__ import annotations

import argparse
from collections import Counter
from pathlib import Path
from typing import Any

from fullcast import spoilers
from fullcast.casting.needs import missing_needs
from fullcast.engine.keys import take_path
from fullcast.engine.plan import PlanContext, chapter_annotation, needs_error, plan_chapter
from fullcast.engine.retakes import Retakes, unused_note
from fullcast.engine.take import Plan
from fullcast.languages.base import TAKE_SECONDS
from fullcast.project import Project
from fullcast.spoilers import FullcastError


def _project(args: argparse.Namespace) -> Project:
    return Project.load(args.project) if args.project else Project.find()


def volume_chapters(project: Project, volume: str) -> list[str]:
    """Annotated chapters of ``volume`` (``annotations/<vol>/<number>.json``), in order."""
    project.volume_settings(volume)  # validates the name
    folder = project.annotations_dir / volume
    names = [p.stem for p in folder.glob("*.json")] if folder.is_dir() else []
    return sorted((n for n in names if n.isdigit()), key=int)


def plan_volume(
    project: Project, volume: str, chapters: list[str] | None = None, *, rehash: bool = False
) -> list[Plan]:
    """Plans of the chapters of ``volume`` (all annotated ones by default). The needs of
    every chapter are checked first and refused together, in one ``PlanError``."""
    context = PlanContext.load(project, volume, rehash=rehash)
    names = chapters or volume_chapters(project, volume)
    annotations = [chapter_annotation(project, volume, name) for name in names]
    needs = missing_needs(annotations, context.cast)
    if needs:
        raise needs_error(project, volume, needs)
    plans = [
        plan_chapter(annotation, context, merge=context.settings.merges(annotation.chapter))
        for annotation in annotations
    ]
    context.hashes.save()
    return plans


def unused_retakes(project: Project, volume: str, plans: list[Plan]) -> int:
    """Retake entries of ``volume`` that no take of ``plans`` (the whole volume) uses."""
    return Retakes.load(project, volume).unused(plans)


def summary(project: Project, plans: list[Plan], chars_per_second: float) -> dict[str, Any]:
    takes = [t for plan in plans for t in plan]
    distinct = {t.key: t for t in takes}
    # a speech tag keeps only the tag once its carrier is cut off
    spoken = sum(len(t.tag_text or t.text) for t in takes)
    seconds = spoken / chars_per_second + sum(t.pause_before for t in takes)
    steps = Counter(t.steps for t in distinct.values())
    return {
        "takes": len(takes),
        "distinct": len(distinct),
        "characters": sum(len(t.text) for t in distinct.values()),
        "made": sum(take_path(project, k).is_file() for k in distinct),
        "minutes": round(seconds / 60, 1),
        "skipped": sum(len(plan.skipped) for plan in plans),
        "steps": dict(sorted(steps.items())),
        "voices": dict(sorted(Counter(t.voice for t in takes).items())),
    }


def _run(args: argparse.Namespace) -> int:
    project = _project(args)
    if args.chapter:
        known = volume_chapters(project, args.volume)
        chapter = next((c for c in known if _same_chapter(c, args.chapter)), None)
        if chapter is None:
            raise FullcastError(
                "{where}: no annotated chapter there (no annotations/{where}.json); "
                "{count} annotated chapter(s) in this volume",
                project=project,
                volume=args.volume,
                where=Path(args.volume) / args.chapter,
                count=len(known),
            )
        # one chapter is planned alone: another chapter's needs never refuse it
        plans = plan_volume(project, args.volume, [chapter], rehash=args.rehash)
        every = None
    else:
        plans = every = plan_volume(project, args.volume, rehash=args.rehash)
    language_rate = speech_rate(project)
    found = summary(project, plans, language_rate)
    steps = ", ".join(f"{count}: {n}" for count, n in found["steps"].items()) or "none"
    print(
        f"{args.volume}: {len(plans)} chapter(s), {found['takes']} take(s) "
        f"({found['distinct']} distinct, {found['made']} already made), "
        f"{found['characters']} characters to synthesise, about {found['minutes']} min of "
        f"audio, {found['skipped']} segment group(s) skipped; steps {steps}"
    )
    # unused retakes need the whole volume: told only when the whole volume is planned
    unused = unused_retakes(project, args.volume, every) if every is not None else 0
    if unused:
        print(f"note: {unused_note(args.volume, unused)}")
    print(
        spoilers.redact(
            project,
            args.volume,
            "{volume}: takes by voice",
            {voice: n for voice, n in found["voices"].items()} or None,
            volume=Path(args.volume),
        )
    )
    return 0


def _same_chapter(name: str, asked: str) -> bool:
    return name == asked or (asked.isdigit() and int(name) == int(asked))


def speech_rate(project: Project) -> float:
    """Characters spoken per second of audio in the project's language (for estimates)."""
    from fullcast.languages import get_language

    return get_language(project.language).max_chunk_chars / TAKE_SECONDS


def register(subparsers: Any) -> None:
    """Register ``fullcast plan``."""
    parser = subparsers.add_parser(
        "plan", help="count the takes a volume or chapter would need (no generation)"
    )
    parser.add_argument("volume", help="volume name, e.g. vol03")
    parser.add_argument("chapter", nargs="?", help="chapter number, e.g. 07 (default: all)")
    parser.add_argument("--project", help="project folder (default: found from here)")
    parser.add_argument("--rehash", action="store_true", help="read every reference and LoRA again")
    parser.set_defaults(handler=_run)
