"""``fullcast assemble <vol> [chapters] [--no-relisten]``: chapters from their stored takes.

Every take must be made (``fullcast generate``); a chapter with a take missing is refused
with the missing keys (counted only past ``read_up_to``). The screen shows numbers and paths
only: takes, duration, extracts to relisten by kind, and whether the chapter is new (a first
assembly, or most takes changed): then it is to be listened to whole. Several chapters are
assembled at once (``assembly.parallel``).
"""

from __future__ import annotations

import argparse
import shlex
import subprocess
import sys
from typing import Any

from fullcast import spoilers
from fullcast.assembly.chapter import ChapterAudio, WriteError
from fullcast.assembly.parallel import assemble_chapters
from fullcast.assembly.relisten import KINDS
from fullcast.engine.commands import plan_volume
from fullcast.engine.generate import chapter_names
from fullcast.project import Project


def _clock(seconds: float) -> str:
    return f"{int(seconds // 60)}:{seconds % 60:04.1f}"


def summary_line(audio: ChapterAudio, project: Project) -> str:
    timeline = audio.timeline
    seconds = timeline.samples / timeline.rate if timeline.rate else 0.0
    relisten = ""
    if audio.relisten is not None:
        kinds = audio.relisten.kinds()
        shown = ", ".join(f"{k} {kinds[k]}" for k in KINDS if kinds[k])
        if shown:
            relisten = f"; {len(audio.relisten.paths)} extract(s) to relisten ({shown})"
        if audio.relisten.whole:
            relisten += "; new chapter: listen to it whole"
    where = spoilers.public_path(project, audio.path)
    return (
        f"{timeline.volume}/{timeline.chapter}: {len(timeline.takes)} takes, {_clock(seconds)}"
        f"{relisten} -> {where}"
    )


def _run(args: argparse.Namespace) -> int:
    project = Project.load(args.project) if args.project else Project.find()
    plans = plan_volume(project, args.volume, chapter_names(project, args.volume, args.chapters))
    try:
        for audio in assemble_chapters(
            plans, project.root, project=project, relisten=not args.no_relisten
        ):
            print(summary_line(audio, project), flush=True)
    except WriteError as error:  # a file busy or a share offline: running again finishes
        parts = [
            "fullcast",
            "assemble",
            args.volume,
            *args.chapters,
            "--project",
            str(project.root),
        ]
        parts += ["--no-relisten"] if args.no_relisten else []
        # quoted for the shell of this system, as produce's resume line
        again = subprocess.list2cmdline(parts) if sys.platform == "win32" else shlex.join(parts)
        print(f"error: {error.render()}; retry with: {again}", file=sys.stderr)
        return 1
    return 0


def register(subparsers: Any) -> None:
    """Register ``fullcast assemble``."""
    parser = subparsers.add_parser(
        "assemble", help="put each chapter together from its takes (all must be made)"
    )
    parser.add_argument("volume", help="volume name, e.g. vol03")
    parser.add_argument("chapters", nargs="*", help="chapter numbers (default: all)")
    parser.add_argument("--project", help="project folder (default: found from here)")
    parser.add_argument(
        "--no-relisten", action="store_true", help="write no extracts to listen to again"
    )
    parser.set_defaults(handler=_run)
