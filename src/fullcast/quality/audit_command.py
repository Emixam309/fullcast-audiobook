"""``fullcast audit <vol> [--retake]``: words said wrong across a volume (``quality.audit``).

The screen shows counts only. The details (each line to retake with its words, the warnings,
counts per word and per voice, each voice's usual distance and drift bound, the place of each
in the assembled chapter when there is one) go to ``build/audit/<vol>.json``, or to
``build/private/`` past ``read_up_to``.
``--retake`` asks a retake of every line found (``retakes/<vol>.json``). The volume's most
suspect takes by sound join ``to_listen`` (reason ``suspect``), and the extracts to relisten
of each chapter assembled are written again with them (``listened.json`` untouched).
``--complete-records`` first completes the records of takes already made with Whisper's
probability of each expected word and with the distances of their voice to its references
(``quality.complete``), then writes the extracts to relisten again.

Exit code 0 when every take of the volume was audited; 1 when takes are not made (the audit
is incomplete: what was audited is still reported and written).
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import sys
from pathlib import Path
from typing import Any

from fullcast import spoilers
from fullcast.assembly.chapter import AssemblyError, chapter_path, read_chapter, timeline_path
from fullcast.engine.retakes import Retakes
from fullcast.project import Project
from fullcast.quality.audit import SUSPECT, AuditReport, Finding, audit_volume

AUDIT_DIR = Path("build") / "audit"


def _places(
    project: Project, report: AuditReport
) -> tuple[dict[tuple[str, str], float], list[str]]:
    """Start of each take in its assembled chapter, by (chapter, key), read with
    ``read_chapter``; and the chapters assembled whose audio and timeline do not match
    (interrupted assembly, changed file): their places are left out, never guessed. A chapter
    not assembled has no places and no note."""
    places: dict[tuple[str, str], float] = {}
    unmatched: list[str] = []
    chapters = {f.chapter for f in report.findings()} | {
        t.chapter for t in (*report.to_listen, *report.suspects)
    }
    for chapter in sorted(chapters):
        audio = chapter_path(Path(project.root), report.volume, chapter)
        if not audio.exists() and not timeline_path(audio).exists():
            continue
        try:
            timeline = read_chapter(audio, project)
        except AssemblyError:
            unmatched.append(chapter)
            continue
        if report.chapter_keys.get(chapter) != [entry.key for entry in timeline.takes]:
            unmatched.append(chapter)
            continue
        for entry in timeline.takes:
            places.setdefault((chapter, entry.key), entry.start)
    return places, unmatched


def details(project: Project, report: AuditReport) -> dict[str, Any]:
    places, unmatched = _places(project, report)

    def item(finding: Finding) -> dict[str, Any]:
        out = dataclasses.asdict(finding)
        out["segment_ids"] = list(finding.segment_ids)
        out["places"] = [[c, list(ids)] for c, ids in finding.places]
        start = places.get((finding.chapter, finding.key))
        if start is not None:
            out["in_chapter"] = round(start + finding.at, 1)
        return out

    return {
        "volume": report.volume,
        "audited": report.audited,
        "not_made": report.not_made,
        "without_words": report.without_words,
        "chapters_without_places": unmatched,
        "retakes": [
            {
                "chapter": r.chapter,
                "segment_ids": list(r.segment_ids),
                "places": [[c, list(ids)] for c, ids in r.places],
                "key": r.key,
                "voice": r.voice,
                "weight": r.weight,
                "findings": [item(f) for f in r.findings],
            }
            for r in report.retakes
        ],
        "warnings": [item(f) for f in report.warnings],
        "to_listen": [
            {
                "chapter": t.chapter,
                "segment_ids": list(t.segment_ids),
                "places": [[c, list(ids)] for c, ids in t.places],
                "key": t.key,
                "voice": t.voice,
                "reason": t.reason,
                **(
                    {"in_chapter": round(places[(t.chapter, t.key)], 1)}
                    if (t.chapter, t.key) in places
                    else {}
                ),
            }
            for t in report.to_listen
        ]
        + [
            {
                "chapter": t.chapter,
                "segment_ids": list(t.segment_ids),
                "places": [[c, list(ids)] for c, ids in t.places],
                "key": t.key,
                "voice": t.voice,
                "reason": SUSPECT,
                "suspicion": t.suspicion,
                "parts": [[code, value] for code, value in t.parts],
                **(
                    {"in_chapter": round(places[(t.chapter, t.key)], 1)}
                    if (t.chapter, t.key) in places
                    else {}
                ),
            }
            for t in report.suspects
        ],
        "by_word": dict(report.by_word().most_common()),
        "by_kind": dict(report.by_kind().most_common()),
        "by_voice": dict(report.by_voice().most_common()),
        "voices": [dataclasses.asdict(v) for v in report.voices],
    }


def write_details(project: Project, volume: str, payload: dict[str, Any]) -> Path:
    """Write the details of an audit: ``build/audit/<vol>.json``, or ``build/private/`` past
    ``read_up_to``. Returns the file written."""
    if spoilers.is_hidden(project, volume):
        return Path(project.root) / spoilers.write_private(project, volume, payload)
    path = Path(project.root) / AUDIT_DIR / f"{volume}.json"
    spoilers.atomic_write_text(path, json.dumps(payload, ensure_ascii=False, indent=1) + "\n")
    return path


def relisten_suspects(project: Project, report: AuditReport, unmatched: list[str]) -> int:
    """Write again the extracts to relisten of each chapter of the volume assembled from its
    current takes (``unmatched`` aside), with the suspect takes among them
    (``assembly.chapter.relisten_chapter`` with ``keep_listened``: what was offered stays
    offered, ``listened.json`` is not touched). Returns the number of chapters."""
    from fullcast.assembly.chapter import relisten_chapter
    from fullcast.assembly.relisten import INDEX_FILE, folder_for
    from fullcast.engine.commands import plan_volume

    root = Path(project.root)
    done = 0
    for plan in plan_volume(project, report.volume):
        if not plan.takes or plan.chapter in unmatched:
            continue
        if not chapter_path(root, plan.volume, plan.chapter).exists():
            continue
        if not (folder_for(root, plan) / INDEX_FILE).exists():
            continue
        keys = {s.key for s in report.suspects}
        try:
            relisten_chapter(plan, root, project=project, keep_listened=True, suspect=keys)
        except AssemblyError:  # a take not made or unreadable: the extracts stay as they were
            continue
        done += 1
    return done


def ask_retakes(project: Project, report: AuditReport) -> int:
    """A retake of every line of the report; returns the number of lines."""
    lines = list(dict.fromkeys(r.line_key for r in report.retakes))
    ask_lines(project, report.volume, lines)
    return len(lines)


def ask_lines(
    project: Project, volume: str, lines: list[str], *, compare: dict[str, str] | None = None
) -> None:
    """A retake of each line key of ``lines``, in one locked change of the retakes file."""
    if lines:
        with Retakes.locked(project, volume):
            retakes = Retakes.load(project, volume)
            for line in lines:
                old = retakes.number(line)
                retakes.bump(line)
                if compare is not None:
                    retakes.pending[line] = (old, compare[line])
            retakes.save()


def _run(args: argparse.Namespace) -> int:
    project = Project.load(args.project) if args.project else Project.find()
    if args.complete_records:
        from fullcast.music.sessions import default_session
        from fullcast.quality.complete import complete_records

        complete_records(project, args.volume, default_session())
    report = audit_volume(project, args.volume)
    print(
        f"{args.volume}: {report.audited} takes audited ({report.not_made} not made, "
        f"{report.without_words} without word times); {len(report.retakes)} take(s) to "
        f"retake, {len(report.warnings)} warning(s)"
    )
    # said when there is none too, so that nobody opens the details to learn it
    print(
        f"{len(report.to_listen)} speech tag(s) spoken alone to listen to (no take of their "
        "line gave a clean cut; listed in the details under to_listen)"
    )
    print(
        f"{len(report.suspects)} take(s) the most suspect by sound to listen to (at most "
        f"[engine] suspects; listed in the details under to_listen, reason {SUSPECT})"
    )
    own = sum(v.own for v in report.voices)
    print(
        f"{len(report.voices)} voice(s) measured against their references: {own} with a drift "
        f"bound of their own, {len(report.voices) - own} under the fixed one; "
        f"{sum(v.beyond for v in report.voices)} kept take(s) of "
        f"{sum(v.measured for v in report.voices)} beyond (listed by voice in the details)"
    )
    payload = details(project, report)
    where = spoilers.public_path(project, write_details(project, args.volume, payload))
    print(f"details: {where}")
    chapters = relisten_suspects(project, report, payload["chapters_without_places"])
    if chapters:
        print(f"extracts to relisten written again for {chapters} chapter(s)")
    if payload["chapters_without_places"]:
        print(
            f"note: {len(payload['chapters_without_places'])} chapter(s) assembled but not "
            "matching their timeline: their places are left out; assemble them again"
        )
    if args.retake:
        asked = ask_retakes(project, report)
        where = spoilers.public_path(project, Retakes.path_for(project, args.volume))
        print(f"{asked} retake(s) asked in {where}")
    if report.not_made:
        print(
            f"error: {report.not_made} take(s) not made: the audit is incomplete; "
            "run fullcast generate, then audit again",
            file=sys.stderr,
        )
        return 1
    return 0


def register(subparsers: Any) -> None:
    """Register ``fullcast audit``."""
    parser = subparsers.add_parser(
        "audit", help="find words said wrong in a volume, from the stored transcripts"
    )
    parser.add_argument("volume", help="volume name, e.g. vol03")
    parser.add_argument("--project", help="project folder (default: found from here)")
    parser.add_argument("--retake", action="store_true", help="ask a retake of every line found")
    parser.add_argument(
        "--complete-records",
        action="store_true",
        help="first add Whisper's probability of each expected word and the voice's distances "
        "to the records of takes already made (GPU), and write the extracts to relisten again",
    )
    parser.set_defaults(handler=_run)
