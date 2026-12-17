"""``fullcast annotate draft|apply|review|validate <vol> <chapter>``.

Console output is numbers and paths only; story text (titles, quoted words, voice names)
goes through ``spoilers.redact``, so it is hidden past ``read_up_to``.
"""

from __future__ import annotations

import argparse
import json
from collections import Counter
from pathlib import Path
from typing import Any

from fullcast import spoilers
from fullcast.annotation.apply import apply_decisions
from fullcast.annotation.decisions import DecisionError
from fullcast.annotation.draft import chapter_name, draft_chapter, render_listing
from fullcast.annotation.model import (
    AnnotationError,
    annotation_to_json,
    load_annotation,
)
from fullcast.annotation.review import apply_review
from fullcast.annotation.validate import known_voices, validate
from fullcast.project import Project
from fullcast.spoilers import atomic_write_text


def _project(args: argparse.Namespace) -> Project:
    return Project.load(args.project) if args.project else Project.find()


def _draft(project: Project, volume: str, chapter: str):
    text = (project.text_dir / volume / f"{chapter}.txt").read_text(encoding="utf-8")
    return text, draft_chapter(project, volume, chapter)


def _with_project(error: AnnotationError, project: Project, volume: str) -> AnnotationError:
    error.project = project
    error.volume = volume
    return error


def _run_draft(args: argparse.Namespace) -> int:
    project = _project(args)
    chapter = chapter_name(project, args.volume, args.chapter)
    try:
        _, draft = _draft(project, args.volume, chapter)
    except AnnotationError as error:
        raise _with_project(error, project, args.volume) from None
    path = project.build_dir / "annotate" / args.volume / f"{chapter}_draft.tsv"
    atomic_write_text(path, render_listing(draft))
    kinds = Counter(s.listing_kind for s in draft.segments)
    print(
        spoilers.format_message(
            project,
            "{volume}/{chapter}: {count} segments ({quotes} quotes, {tags} dialogue tags, "
            "{breaks} scene breaks) -> {path}",
            dict(
                volume=Path(args.volume),
                chapter=Path(chapter),
                count=len(draft.segments),
                quotes=kinds["quote"],
                tags=kinds["tag"],
                breaks=kinds["break"],
                path=path,
            ),
        )
    )
    return 0


def _annotation_path(project: Project, volume: str, chapter: str) -> Path:
    return project.annotations_dir / volume / f"{chapter}.json"


def _run_apply(args: argparse.Namespace) -> int:
    project = _project(args)
    chapter = chapter_name(project, args.volume, args.chapter)
    decisions_path = project.annotations_dir / args.volume / f"{chapter}_decisions.tsv"
    if not decisions_path.is_file():
        raise AnnotationError("decisions not found: {path}", path=decisions_path)
    target = _annotation_path(project, args.volume, chapter)
    if target.is_file() and not args.force and load_annotation(target).edits:
        raise AnnotationError(
            "{path} holds accepted review changes; apply --force rebuilds it without them "
            "(then run fullcast annotate review again)",
            path=target,
        )
    try:
        _, draft = _draft(project, args.volume, chapter)
        annotation = apply_decisions(draft, decisions_path.read_text(encoding="utf-8"))
    except (AnnotationError, DecisionError) as error:
        raise _with_project(error, project, args.volume) from None
    atomic_write_text(target, annotation_to_json(annotation))
    voices = {s.voice for s in annotation.segments if s.voice}
    print(
        spoilers.format_message(
            project,
            "{count} segments, {voices} voices -> {path}",
            dict(count=len(annotation.segments), voices=len(voices), path=target),
        )
    )
    return 0


def _run_review(args: argparse.Namespace) -> int:
    project = _project(args)
    chapter = chapter_name(project, args.volume, args.chapter)
    review_path = project.annotations_dir / args.volume / f"{chapter}_review.tsv"
    if not review_path.is_file():
        raise AnnotationError("review not found: {path}", path=review_path)
    target = _annotation_path(project, args.volume, chapter)
    before = load_annotation(target)
    try:
        after = apply_review(before, review_path.read_text(encoding="utf-8"))
    except DecisionError as error:
        raise _with_project(error, project, args.volume) from None
    applied = len(after.edits) - len(before.edits)
    if applied:
        atomic_write_text(target, annotation_to_json(after))
    print(
        spoilers.format_message(
            project,
            "{applied} review change(s) applied -> {path}",
            dict(applied=applied, path=target),
        )
    )
    return 0


def _run_validate(args: argparse.Namespace) -> int:
    project = _project(args)
    chapter = chapter_name(project, args.volume, args.chapter)
    annotation = load_annotation(_annotation_path(project, args.volume, chapter))
    text = (project.text_dir / args.volume / f"{chapter}.txt").read_text(encoding="utf-8")
    issues = validate(annotation, text, voices=known_voices(project.root / "characters.json"))
    for issue in issues:
        print(f"{issue.id or '-'}\t{issue.severity}\t{issue.code}\t{issue.message}")
    details: dict[str, Any] = {  # JSON-quoted, so that no value can echo the message
        f"{issue.id or '-'} {issue.code}": json.dumps(issue.details, ensure_ascii=False)
        for issue in issues
        if issue.details
    }
    severities = Counter(issue.severity for issue in issues)
    print(
        spoilers.redact(
            project,
            args.volume,
            "{errors} error(s), {warnings} warning(s), {infos} note(s)",
            details or None,
            errors=severities["error"],
            warnings=severities["warning"],
            infos=severities["info"],
        )
    )
    return 1 if severities["error"] else 0


def register(subparsers: Any) -> None:
    """Register ``fullcast annotate``."""
    parser = subparsers.add_parser("annotate", help="draft, apply, review or validate a chapter")
    steps = parser.add_subparsers(dest="step", metavar="<step>", required=True)
    for name, handler, text in (
        ("draft", _run_draft, "cut a chapter into numbered segments for the annotator"),
        ("apply", _run_apply, "build CC.json from CC_decisions.tsv"),
        ("review", _run_review, "apply the accepted rows of CC_review.tsv to CC.json"),
        ("validate", _run_validate, "check CC.json against the chapter text"),
    ):
        step = steps.add_parser(name, help=text)
        step.add_argument("volume", help="a volume such as vol03")
        step.add_argument("chapter", help="a chapter number such as 03")
        step.add_argument("--project", help="project folder (default: search upwards from here)")
        if name == "apply":
            step.add_argument(
                "--force", action="store_true", help="rebuild even if review changes would be lost"
            )
        step.set_defaults(handler=handler)
