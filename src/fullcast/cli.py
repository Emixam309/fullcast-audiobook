"""Command-line entry point (runs on the host, never imports GPU libraries).

Exit codes: 0 success, 1 any error (a ``FullcastError`` or an unexpected exception).

Unexpected exceptions count as output: their message and traceback may contain story text.
When the project has a ``read_up_to`` boundary, or its boundary cannot be known because
``project.toml`` does not load, the full traceback goes to ``build/private/`` and only the
exception type, the innermost fullcast ``file:line`` and that path are printed. Without a
project or a boundary, the normal traceback is printed. ``KeyboardInterrupt`` is not caught.
"""

import argparse
import sys
import traceback
from collections.abc import Sequence
from pathlib import Path
from types import TracebackType

import fullcast
from fullcast import __version__, events, project, spoilers
from fullcast.annotation import check_command
from fullcast.annotation import commands as annotate
from fullcast.casting import audition
from fullcast.casting import commands as casting
from fullcast.engine import commands as planning
from fullcast.engine import generate as generation
from fullcast.spoilers import FullcastError
from fullcast.text import chapters

COMMAND_MODULES = (
    project,
    events,
    chapters,
    annotate,
    casting,
    audition,
    check_command,
    planning,
    generation,
)

# chapter assembly and the volume audit
from fullcast.assembly import commands as assembly  # noqa: E402
from fullcast.quality import audit_command  # noqa: E402

COMMAND_MODULES += (assembly, audit_command)

# the whole chain of a volume
from fullcast import produce  # noqa: E402

COMMAND_MODULES += (produce,)

# requests and remarks of the review page
from fullcast.review import commands as review  # noqa: E402

COMMAND_MODULES += (review,)

# the machine's GPU guard
from fullcast import gpu_activity  # noqa: E402

COMMAND_MODULES += (gpu_activity,)

# the engine that runs on Windows without Docker
from fullcast import native  # noqa: E402

COMMAND_MODULES += (native,)

# the local page
from fullcast.ui import command as ui  # noqa: E402

COMMAND_MODULES += (ui,)

# the vault
from fullcast.vault import commands as vault  # noqa: E402

COMMAND_MODULES += (vault,)

# the music under the narration
from fullcast.music import commands as music  # noqa: E402

COMMAND_MODULES += (music,)

# respellings tried by ear
from fullcast.text import lexicon_try  # noqa: E402

COMMAND_MODULES += (lexicon_try,)

# the voices kept from one work to the next
from fullcast.casting import bank_commands  # noqa: E402

COMMAND_MODULES += (bank_commands,)

# dubbed media items as a source of voices (lot V)
from fullcast.media import commands as media_commands  # noqa: E402
from fullcast.scout import commands as scout_commands  # noqa: E402

COMMAND_MODULES += (media_commands, scout_commands)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="fullcast",
        description="Turn a novel into a full-cast audiobook.",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    subparsers = parser.add_subparsers(dest="command", metavar="<command>")
    for module in COMMAND_MODULES:
        module.register(subparsers)
    return parser


def _project_root(args: argparse.Namespace) -> Path | None:
    """The folder of the project the command used (``--project`` or found upwards)."""
    given = getattr(args, "project", None)
    start = Path(given if given else Path.cwd()).resolve()
    if given and start.is_file():
        return start.parent
    if given:  # an explicit folder is not searched upwards
        return start if (start / project.CONFIG_NAME).is_file() else None
    return project.find_root(start)


# What runs in a folder of music without a book ([project] music_only); all else needs a book.
MUSIC_ONLY_COMMANDS = ("music", "ui", "status", "request", "guard", "engine")


def _refuse_without_a_book(args: argparse.Namespace) -> None:
    """In a folder that holds music only, one plain line for every command, step or volume
    that needs a book, before the command starts."""
    command = getattr(args, "command", None)
    if command is None or not hasattr(args, "project"):  # a command of no work (``new``)
        return
    step = getattr(args, "step", None) if command == "music" else None
    volume = getattr(args, "volume", None)
    runs = command in MUSIC_ONLY_COMMANDS and step not in music.BOOK_STEPS
    if runs and not volume:
        return
    root = _project_root(args)
    try:
        alone = root is not None and project.Project.load(root).music_only
    except FullcastError:  # the command says what is wrong with the file
        return
    if alone:
        said = " ".join(word for word in ("fullcast", command, step) if word)
        raise FullcastError(
            f"this folder holds music only, without a book: {said}"
            f"{' with a volume' if runs else ''} needs one (docs/music.md)"
        )


def _innermost_fullcast_frame(tb: TracebackType | None) -> str:
    package = Path(fullcast.__file__).resolve().parent
    found = "unknown location"
    for frame, line in traceback.walk_tb(tb):
        try:
            relative = Path(frame.f_code.co_filename).resolve().relative_to(package)
        except (ValueError, OSError):
            continue
        found = f"fullcast/{relative.as_posix()}:{line}"
    return found


def _report_unexpected(error: Exception, args: argparse.Namespace) -> int:
    root = _project_root(args)
    hidden = False
    if root is not None:
        try:
            hidden = project.Project.load(root).read_up_to is not None
        except FullcastError:
            hidden = True  # boundary unknown: fail closed
    if not hidden:
        traceback.print_exception(error, file=sys.stderr)
        return 1
    where = _innermost_fullcast_frame(error.__traceback__)
    summary = f"internal error: {type(error).__name__} at {where}"
    try:
        full = "".join(traceback.format_exception(error))
        path = spoilers.write_private_at(root, None, {"traceback": full})
    except Exception:  # noqa: BLE001 - never show the message, whatever failed
        print(f"{summary} (could not write the details to build/private/)", file=sys.stderr)
        return 1
    print(f"{summary} (traceback: {path})", file=sys.stderr)
    return 1


def configure_streams() -> None:
    """Make stdout and stderr write UTF-8 whatever the console code page is.

    A redirected stream on Windows uses a legacy code page: a Japanese title or an emoji then
    raised ``UnicodeEncodeError`` (stdout) or came out as ``\\uXXXX`` escapes (stderr). A
    character the stream cannot take becomes ``?``, it never raises. Set once, here.
    """
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is None:  # a replaced stream (a test, a host) keeps its own encoding
            continue
        try:
            reconfigure(encoding="utf-8", errors="replace")
        except (ValueError, OSError):  # closed, or no longer reconfigurable
            pass


def main(argv: Sequence[str] | None = None) -> int:
    configure_streams()
    parser = build_parser()
    args = parser.parse_args(argv)
    handler = getattr(args, "handler", None)
    if handler is None:
        parser.print_help()
        return 0
    try:
        _refuse_without_a_book(args)
        return handler(args)
    except FullcastError as error:
        print(f"error: {error.render()}", file=sys.stderr)
        return 1
    except Exception as error:  # noqa: BLE001 - last line of defence for the boundary
        return _report_unexpected(error, args)


if __name__ == "__main__":
    raise SystemExit(main())
