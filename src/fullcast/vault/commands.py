"""``fullcast vault``: the vault of a work (skills/reference/vault.md).

Every output is masked by volume (boundary rules R1 to R4): problem lines are a path, a line, a
severity and a code, never a word of an extract; past ``read_up_to``, only numbers and paths,
and the path of a file of an unread volume only for a command run on that volume. Of the
volumes past the boundary, ``status`` and ``check`` say one bit: upkeep needed, or nothing to do.

Exit codes: 0 success; 1 an error.
"""

from __future__ import annotations

import argparse
import re
import sys
from collections.abc import Iterable
from typing import Any

from fullcast import spoilers
from fullcast.project import ConfigError, Project
from fullcast.vault import VaultError
from fullcast.vault.codes import ERROR, WARNING, Problem
from fullcast.vault.context import build_pack
from fullcast.vault.holdback import held_counts
from fullcast.vault.merge import (
    MERGED,
    NEEDS_MERGE,
    UNMERGED,
    Snapshot,
    check_volume,
    merge_status,
    merge_volume,
    snapshot_before,
    snapshot_through,
)
from fullcast.vault.notes import entity_note
from fullcast.vault.status import broken_inputs, store_problems, store_status
from fullcast.vault.store import (
    STORE_DIR,
    VIEW_DIR,
    extract_path,
    has_vault,
    init_store,
    merged_path,
    private_dir,
    rel,
    split_by_boundary,
    state_path,
    volume_dir,
    write_private,
)
from fullcast.vault.view import (
    EDITED_DIR,
    ViewPlan,
    checked_view,
    view_problems,
    view_state,
    write_view,
)

NO_VAULT = "error: no vault in this project: run fullcast vault init"
PAST_BOUNDARY = "past the boundary: "
VIEW_BUSY = "view: not checked while a merge runs"
VIEW_BROKEN = "view: not checked: an input file does not read"


def _project(args: argparse.Namespace) -> Project:
    return Project.load(args.project) if args.project else Project.find()


def _run_init(args: argparse.Namespace) -> int:
    if init_store(_project(args)):
        print(f"vault created: {STORE_DIR}")
    else:
        print(f"vault already exists: {STORE_DIR}")
    return 0


def _vault_project(args: argparse.Namespace) -> Project | None:
    project = _project(args)
    if not has_vault(project):
        print(NO_VAULT, file=sys.stderr)
        return None
    return project


def _volume_number(volume: str) -> int:
    number = spoilers.volume_number(volume)
    if number is None:
        raise spoilers.FullcastError("invalid volume name: expected vol and a number")
    return number


def _is_read(project: Project, volume: str) -> bool:
    return bool(split_by_boundary(project, [volume])[0])


def _report(problems: Iterable[Problem], note: str | None = None) -> int:
    """Each problem line, ``note`` if any, then the counts; 1 when there is an error."""
    problems = list(problems)
    for problem in problems:
        print(problem.render())
    if note is not None:
        print(note)
    errors = sum(1 for p in problems if p.severity == ERROR)
    warnings = sum(1 for p in problems if p.severity == WARNING)
    print(f"{errors} errors, {warnings} warnings")
    return 1 if errors else 0


def _probe_through(project: Project, volume: str) -> list[Problem]:
    """The unreadable inputs of the volumes up to ``volume``, at the first that has one; no
    later volume is opened. Of another unread volume, one line on ``volume``, a count only."""
    number = _volume_number(volume)
    for name in project.volumes():
        if _volume_number(name) > number:
            continue
        bad = broken_inputs(project, name)
        if not bad:
            continue
        if name == volume or _is_read(project, name):
            return [Problem(path, 0, "bad_line") for path in bad]
        where = rel(project, volume_dir(project, volume))
        return [Problem(where, 0, "bad_line", count=len(bad))]
    return []


def _unreadable_copies(project: Project, volume: str, asked: str | None) -> list[Problem]:
    """``needs_merge`` (error) for each merged copy up to ``volume`` that does not read. Of an
    unread volume other than ``asked``, one line on ``asked``, with their number."""
    problems: list[Problem] = []
    hidden = 0
    for name, chapter in snapshot_through(project, volume).unreadable:
        if name == asked or _is_read(project, name):
            path = rel(project, merged_path(project, name, chapter))
            problems.append(Problem(path, 0, "needs_merge", severity=ERROR))
        else:
            hidden += 1
    if hidden and asked is not None:
        where = rel(project, volume_dir(project, asked))
        problems.append(Problem(where, 0, "needs_merge", severity=ERROR, count=hidden))
    return problems


def _run_check(args: argparse.Namespace) -> int:
    project = _vault_project(args)
    if project is None:
        return 1
    if args.volume is None:
        status = store_status(project)
        problems: list[Problem] = []
        for volume in status.read:
            if volume.status == MERGED:
                problems += check_volume(project, volume.volume)
        if status.read:
            problems += _unreadable_copies(project, status.read[-1].volume, None)
        problems += store_problems(project, status)
        plan, note = _checked(project, status.broken, write_held=False)
        if plan is not None:
            problems += view_problems(project, plan)
        return _report(problems, note)
    broken = _probe_through(project, args.volume)
    if broken:
        return _report(broken)
    if args.chapter is not None:
        return _report(check_volume(project, args.volume, chapter=args.chapter))
    problems = check_volume(project, args.volume)
    return _report(problems + _unreadable_copies(project, args.volume, args.volume))


def _checked(
    project: Project, broken: list[str], *, write_held: bool
) -> tuple[ViewPlan | None, str | None]:
    """The plan of the view, or the one line that stands for all its checks."""
    if broken:
        return None, VIEW_BROKEN
    plan = checked_view(project, write_held=write_held)
    return (plan, None) if plan is not None else (None, VIEW_BUSY)


def _paths(title: str, paths: list[str]) -> None:
    print(f"{title}: {len(paths)}")
    for path in paths:
        print(f"  {path}")


def _run_merge(args: argparse.Namespace) -> int:
    project = _vault_project(args)
    if project is None:
        return 1
    volume = args.volume
    broken = _probe_through(project, volume)
    if broken:
        return _report(broken)
    report = merge_volume(project, volume)
    if not report.merged:
        code = _report(report.problems)
        if any(p.code == "out_of_order" for p in report.problems):
            number = _volume_number(volume)
            for name in project.volumes():
                if _volume_number(name) >= number or not _is_read(project, name):
                    continue
                if merge_status(project, name) in (UNMERGED, NEEDS_MERGE):
                    print(f"  {rel(project, volume_dir(project, name))}")
        return code or 1
    for problem in report.problems:
        print(problem.render())
    print(
        f"merged {volume}: {report.extracts} extracts, {report.entities} entities, "
        f"{report.facts} facts"
    )
    number = _volume_number(volume)
    later = [name for name in project.volumes() if _volume_number(name) > number]
    later_read, _beyond = split_by_boundary(project, later)
    if later_read:
        read = set(later_read)
        still = [name for name in report.later_still_merged if name in read]
        again = [name for name in report.later_to_merge_again if name in read]
        print(f"later volumes: {len(still)} still merged, {len(again)} to merge again")
        for name in again:
            print(f"  {rel(project, state_path(project, name))}")
    return 0


def _run_status(args: argparse.Namespace) -> int:
    project = _vault_project(args)
    if project is None:
        return 1
    status = store_status(project)
    print(f"vault: {STORE_DIR}")
    print(f"boundary: {project.read_up_to or 'none'}")
    if status.broken:
        _paths("unreadable inputs", status.broken)
    print(f"merged: {sum(1 for v in status.read if v.status == MERGED)} volumes")
    _paths(
        "not merged yet",
        [rel(project, volume_dir(project, v.volume)) for v in status.read if v.status == UNMERGED],
    )
    _paths(
        "to merge again",
        [rel(project, state_path(project, v.volume)) for v in status.read if v.again],
    )

    def extracts(volume: str, chapters: list[str]) -> list[str]:
        return [rel(project, extract_path(project, volume, chapter)) for chapter in chapters]

    _paths("pending extracts", [p for v in status.read for p in extracts(v.volume, v.pending)])
    _paths(
        "chapters without extract",
        [p for v in status.read for p in extracts(v.volume, v.missing)],
    )
    _paths("recheck", [p for v in status.read for p in extracts(v.volume, v.recheck)])
    plan, note = _checked(project, status.broken, write_held=True)
    if plan is None:
        print(note)
    else:
        counts = held_counts(plan.details)
        print(f"held out of the view: {sum(counts.values())}")
        for volume in status.read:
            if counts.get(volume.volume):
                print(f"  {rel(project, volume_dir(project, volume.volume))}")
        print(f"view: {view_state(project, plan)}")
    print(PAST_BOUNDARY + ("upkeep needed" if status.upkeep else "nothing to do"))
    return 0


_HANDLE = re.compile(r"[0-9a-fA-F]{8,}")
SHOW_UNKNOWN = "nothing by that name or handle at this point"
SHOW_NAME_PAST = "past read_up_to, name the entity by its handle"
SHOW_NOTHING_READ = "nothing is readable yet: read_up_to is vol00"
SHOW_BROKEN = "an input file does not read: run fullcast vault check"
SHOW_SEVERAL = "several entities go by that name: use a handle"


def _refuse(text: str) -> int:
    print(text, file=sys.stderr)
    return 1


def _show_snapshot(project: Project, volume: str | None, chapter: str | None) -> Snapshot | None:
    """The snapshot of the point; None when an input up to the point does not read (no path of
    it goes out: it may be that of an unread volume other than the point's)."""
    try:
        if chapter is not None:
            assert volume is not None
            return snapshot_before(project, volume, chapter)
        return snapshot_through(project, volume)
    except (ConfigError, VaultError, OSError):
        limit = None if volume is None else _volume_number(volume)
        for name in project.volumes():
            if limit is not None and _volume_number(name) > limit:
                continue
            if broken_inputs(project, name):
                return None
        raise


def _run_show(args: argparse.Namespace) -> int:
    project = _vault_project(args)
    if project is None:
        return 1
    as_of = args.as_of or []
    if len(as_of) > 2:
        raise spoilers.FullcastError("--as-of takes a volume and, optionally, a chapter")
    volume = as_of[0] if as_of else project.read_up_to
    chapter = as_of[1] if len(as_of) == 2 else None
    if volume is not None:
        _volume_number(volume)
    if chapter is not None and not chapter.isdigit():
        raise spoilers.FullcastError("invalid chapter: expected a number")
    if not as_of and volume is not None and _volume_number(volume) == 0:
        return _refuse(SHOW_NOTHING_READ)
    is_handle = bool(_HANDLE.fullmatch(args.entity))
    if volume is not None and project.is_restricted(volume) and not is_handle:
        return _refuse(SHOW_NAME_PAST)
    snapshot = _show_snapshot(project, volume, chapter)
    if snapshot is None:
        return _refuse(SHOW_BROKEN)
    registry = snapshot.registry
    if is_handle:
        entity = registry.get(args.entity.lower()) or registry.find(args.entity)
    else:
        entity = registry.find(args.entity)
        if entity is None:
            bearers = registry.with_alias(args.entity)
            if len(bearers) > 1:
                return _refuse(SHOW_SEVERAL)
            entity = bearers[0] if bearers else None
    if entity is None:
        return _refuse(SHOW_UNKNOWN)
    point = "all" if volume is None else volume + ("" if chapter is None else f"-{chapter}")
    # a handle names the file as typed: the handle of the entity a same joined it to (maybe in
    # an unread volume) never goes out
    stem = args.entity.lower() if is_handle else entity.handle
    path = write_private(project, f"show/{stem}-{point}.md", entity_note(entity, registry))
    print(f"show: {rel(project, path)}")
    print(f"merged through: {snapshot.volumes[-1] if snapshot.volumes else 'none'}")
    return 0


CONTEXT_NO_VAULT = "no vault in this project"
CONTEXT_UNKNOWN = "no such chapter in this volume"


def _run_context(args: argparse.Namespace) -> int:
    project = _project(args)
    if not has_vault(project):
        print(CONTEXT_NO_VAULT)
        return 0
    volume, chapter = args.volume, args.chapter
    number = _volume_number(volume)
    if not chapter.isdigit():
        raise spoilers.FullcastError("invalid chapter: expected a number")
    text = project.text_dir / volume / f"{chapter}.txt"
    annotation = project.annotations_dir / volume / f"{chapter}.json"
    if not (text.is_file() or annotation.is_file()):
        return _refuse(CONTEXT_UNKNOWN)
    try:
        report = build_pack(project, volume, chapter, reviewer=args.reader == "reviewer")
    except (ConfigError, VaultError, OSError):
        # the error may name a file of an unread volume other than this one: it never goes out
        for name in project.volumes():
            if _volume_number(name) <= number and broken_inputs(project, name):
                return _refuse(SHOW_BROKEN)
        raise
    assert report.path is not None
    kept = report.kept
    print(f"context: {rel(project, report.path)}")
    print(
        f"entities: {kept['character']} characters, {kept['place']} places, "
        f"{kept['term']} terms; left out: {report.left_out}; size: {report.size}; "
        f"merged through: {report.merged_through or 'none'}"
    )
    return 0


VIEW_NOTHING_READ = "nothing is readable yet: read_up_to is vol00"


def _run_view(args: argparse.Namespace) -> int:
    project = _vault_project(args)
    if project is None:
        return 1
    report = write_view(project)
    print(f"view: {VIEW_DIR}")
    if report.kept_in_place:
        print(f"view kept as it is: {len(report.waiting)} read volumes wait for their merge")
        for volume in report.waiting:
            print(f"  {rel(project, volume_dir(project, volume))}")
        return 0
    if report.boundary is None:
        print(f"no boundary: everything merged is shown, {report.notes} notes")
    elif _volume_number(report.boundary) == 0:
        print(VIEW_NOTHING_READ)
    else:
        print(f"through {report.boundary}: {report.notes} notes")
    print(f"{report.written} files written, {report.removed} removed")
    print(f"{report.held_lines} lines held, {report.held_summaries} summaries left out")
    if report.edited_saved:
        edited = rel(project, private_dir(project) / EDITED_DIR)
        print(f"{report.edited_saved} edited files saved under {edited}")
    if report.waiting:
        print(f"the vault is merged through {report.through or 'none'} only")
    return 0


def register(subparsers: Any) -> None:
    """Register ``fullcast vault``."""
    parser = subparsers.add_parser(
        "vault", help="the vault of the work: what each chapter establishes, dated"
    )
    steps = parser.add_subparsers(dest="step", metavar="<step>", required=True)
    init = steps.add_parser("init", help="create the empty vault (vault-store/)")
    init.set_defaults(handler=_run_init)
    check = steps.add_parser(
        "check", help="check the extracts: of a volume, of one chapter, or of the whole store"
    )
    check.add_argument("volume", nargs="?", help="a volume such as vol03")
    check.add_argument("chapter", nargs="?", help="a chapter such as 07: its extract alone")
    check.set_defaults(handler=_run_check)
    merge = steps.add_parser("merge", help="merge a volume's extracts, in the order of volumes")
    merge.add_argument("volume", help="a volume such as vol03")
    merge.set_defaults(handler=_run_merge)
    status = steps.add_parser("status", help="what is merged, pending, or to merge again")
    status.set_defaults(handler=_run_status)
    show = steps.add_parser(
        "show", help="write the note of an entity as of a point (default: the end of read_up_to)"
    )
    show.add_argument("entity", help="a name, or a handle (needed past read_up_to)")
    show.add_argument(
        "--as-of",
        nargs="+",
        metavar="VOL [CC]",
        help="the end of a volume, or the point just before one of its chapters",
    )
    show.set_defaults(handler=_run_show)
    context = steps.add_parser(
        "context", help="write the context pack of a chapter: what the vault knew just before it"
    )
    context.add_argument("volume", help="a volume such as vol03")
    context.add_argument("chapter", help="a chapter such as 07")
    context.add_argument(
        "--for",
        dest="reader",
        choices=("annotator", "reviewer"),
        default="annotator",
        help="who reads the pack (default: annotator); a reviewer's pack is larger",
    )
    context.set_defaults(handler=_run_context)
    view = steps.add_parser(
        "view", help="write the reading view to vault/, up to read_up_to, through the hold"
    )
    view.set_defaults(handler=_run_view)
    for step in (init, check, merge, status, show, context, view):
        step.add_argument("--project", help="project folder (default: search upwards from here)")
