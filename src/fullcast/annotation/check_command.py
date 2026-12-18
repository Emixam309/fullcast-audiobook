"""``fullcast check <vol>`` and ``fullcast check --all``.

Prints one summary per volume (counts by check), then every finding with its details for a
volume up to ``read_up_to``; past it, counts only, the findings going to ``build/private/``.
A finding that relies on what volumes past ``read_up_to`` tell (a gender learned there, a
name heard only there) is never shown, whatever the volume. Exit code 1 if there is any
error, 0 with warnings only.
"""

from __future__ import annotations

import argparse
from collections import Counter
from pathlib import Path
from typing import Any

from fullcast import spoilers
from fullcast.annotation.accepted import load_accepted, unused_finding
from fullcast.annotation.checks import Report, check_volume
from fullcast.annotation.findings import Finding
from fullcast.project import ConfigError, Project


def _project(args: argparse.Namespace) -> Project:
    return Project.load(args.project) if args.project else Project.find()


def _line(finding: Finding) -> str:
    text = f"{finding.where} {finding.severity} {finding.check}: {finding.message}"
    if finding.details:
        text += f" | {finding.details}"
    if finding.key:
        text += f" [key {finding.key}]"
    return text


def render(project: Project, report: Report) -> list[str]:
    """The console lines of one report, safe for its volume."""
    findings = report.errors + report.warnings
    shown = [f for f in findings if not f.beyond]
    beyond = [f for f in findings if f.beyond]
    checks = sorted(Counter(f.check for f in findings).items())
    counts = ", ".join(f"{check} {count}" for check, count in checks)
    template = "{volume}: {errors} error(s), {warnings} warning(s), {accepted} accepted" + (
        f" ({counts})" if counts else ""
    )
    lines = [
        spoilers.redact(
            project,
            report.volume,
            template,  # check codes are written in code: never story text
            {f"{n + 1:03d}": _line(f) for n, f in enumerate(shown)} or None,
            volume=Path(report.volume),
            errors=len(report.errors),
            warnings=len(report.warnings),
            accepted=report.accepted,
        )
    ]
    if beyond:
        lines.append(
            spoilers.redact(
                project,
                None,
                "{volume}: {count} warning(s) rely on volumes past read_up_to",
                {f"{n + 1:03d}": _line(f) for n, f in enumerate(beyond)},
                volume=Path(report.volume),
                count=len(beyond),
            )
        )
    if report.references is not None and any(report.references):
        # counts only: the voices and files are listed by cast check, redacted there
        problems, warnings = report.references
        lines.append(
            f"{report.volume}: the references of the volume have {problems} problem(s) and "
            f"{warnings} warning(s) in `fullcast cast check {report.volume}`: read them there"
        )
    lines += [f"note: {note}" for note in report.skipped]
    return lines


def _run_check(args: argparse.Namespace) -> int:
    project = _project(args)
    if args.all == (args.volume is not None):
        raise ConfigError("fullcast check: give one volume, or --all")
    volumes = project.volumes() if args.all else [args.volume]
    failed = False
    used: set[int] = set()
    reports = []
    for volume in volumes:
        report = check_volume(project, volume)
        for line in render(project, report):
            print(line)
        failed = failed or bool(report.errors)
        used |= report.used
        reports.append(report)
    if args.all:
        lines, _ = load_accepted(project)
        for line in lines:
            # unused only if its check ran on every chapter of every volume
            everywhere = all(r.ran_everywhere(line.check) for r in reports)
            if line.volume is None and line.line not in used and everywhere:
                print(f"warning: {unused_finding(line).message}")
    return 1 if failed else 0


def register(subparsers: Any) -> None:
    """Register ``fullcast check``."""
    parser = subparsers.add_parser(
        "check", help="every check of a volume before generation (annotations, lexicon, voices)"
    )
    parser.add_argument("volume", nargs="?", help="a volume such as vol03")
    parser.add_argument("--all", action="store_true", help="every volume of the project")
    parser.add_argument("--project", help="project folder (default: search upwards from here)")
    parser.set_defaults(handler=_run_check)
