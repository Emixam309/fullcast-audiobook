"""``fullcast request`` and ``fullcast remarks``: the AI's side of the review store.

A request on a volume past ``read_up_to`` (or on no volume while a boundary is set) that is
not ``anonymous`` shows ids, kinds, states and volumes only; its text goes to
``build/private/``. The same holds for a remark on such a volume.

Exit codes: 0 success; 1 an error; ``request wait``: 3 when the time given ran out.
"""

from __future__ import annotations

import argparse
import json
import math
import sys
import time
from pathlib import Path, PurePosixPath
from typing import Any

from fullcast import spoilers
from fullcast.project import Project
from fullcast.review.remarks import DOUBTS, REMADE_BOOK, RemarkLog, doubts_of, take_changed
from fullcast.review.requests import (
    VARIANT_KINDS,
    Request,
    RequestStore,
    ReviewError,
)

EXIT_TIMEOUT = 3
EXIT_HIDDEN = 4  # ``wait`` on a request the page hides: to be answered in chat
POLL_SECONDS = 1.0


def _project(args: argparse.Namespace) -> Project:
    return Project.load(args.project) if args.project else Project.find()


def _json(data: Any) -> None:
    print(json.dumps(data, indent=2, ensure_ascii=False))


# -- fullcast request -------------------------------------------------------------------------


def _run_new(args: argparse.Namespace) -> int:
    project = _project(args)
    path = Path(args.file)
    try:
        spec = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise ReviewError("{path}: file not found", path=path) from None
    except (ValueError, UnicodeDecodeError) as error:
        raise ReviewError(
            "{path}: not valid JSON (line {line})", path=path, line=getattr(error, "lineno", 0)
        ) from None
    print(RequestStore(project).create(spec))
    return 0


def _summary(store: RequestStore, request: Request) -> dict[str, Any]:
    row: dict[str, Any] = {
        "id": request.id,
        "kind": request.kind,
        "state": store.state(request),
        "volume": request.volume,
        "anonymous": request.anonymous,
        "created_at": request.created_at,
    }
    if store.is_hidden(request):
        row["hidden"] = True
    else:
        row["title"] = request.title
    return row


def _run_list(args: argparse.Namespace) -> int:
    store = RequestStore(_project(args))
    wanted = "open" if args.open else "answered" if args.answered else None
    rows = []
    for request_id in store.ids():
        try:
            row = _summary(store, store.load(request_id))
        except ReviewError:  # one file that cannot be read does not hide the others
            row = {"id": request_id, "state": "unreadable"}
        if wanted is None or row["state"] == wanted:
            rows.append(row)
    if args.json:
        _json(rows)
        return 0
    if not rows:
        print("no request")
    for row in rows:
        if row["state"] == "unreadable":
            print(f"{row['id']}  unreadable  (its request.json cannot be read)")
            continue
        title = "(past read_up_to: text hidden)" if row.get("hidden") else row["title"]
        print(f"{row['id']}  {row['state']:<8}  {row['kind']:<10}  {row['volume'] or '-'}  {title}")
    hidden = sum(1 for r in rows if r.get("hidden"))
    if hidden:
        print(f"{hidden} request(s) past read_up_to: text hidden (fullcast request show <id>)")
    return 0


def show_data(store: RequestStore, request: Request) -> dict[str, Any]:
    """Everything about a request for the AI. Labels and sources of a blind request appear
    only once it is answered (the owner may run this command too)."""
    answer = store.answer_ungated(request.id)
    reveal = not request.blind or answer is not None
    items = []
    for item in request.items:
        out: dict[str, Any] = {
            "id": item.id,
            "question": item.question,
            "select": item.select,
            "facts": [{"label": label, "value": value} for label, value in item.facts],
        }
        if request.kind in VARIANT_KINDS or item.has_variants:  # a choice may have sounds
            out["variants"] = [
                {"media": v.media, "label": v.label, "source": v.source}
                if reveal
                else {"media": v.media}
                for v in item.variants
            ]
        if request.kind in VARIANT_KINDS:
            out["defects"] = list(item.defects)
        else:
            out["options"] = [{"id": o.id, "text": o.text} for o in item.options]
            out["other"] = item.other
        if request.kind == "transition":
            out["transition"] = item.transition
            out["splices"] = list(item.splices)
        items.append(out)
    data: dict[str, Any] = {
        "id": request.id,
        "kind": request.kind,
        "state": store.state(request),
        "title": request.title,
        "volume": request.volume,
        "anonymous": request.anonymous,
        "blind": request.blind,
        "created_at": request.created_at,
        "closed_at": request.closed_at,
    }
    if request.voice is not None:
        data["voice"] = request.voice
    data["items"] = items if not request.legacy else request.raw.get("items", [])
    if request.legacy:
        data["legacy"] = True
    data["answer"] = answer
    return data


def format_show(data: dict[str, Any]) -> str:
    lines = [
        f"{data['id']}  {data['kind']}  {data['state']}  {data['volume'] or '-'}"
        + ("  (blind)" if data["blind"] else "")
        + ("  (anonymous)" if data["anonymous"] else ""),
        f"Title: {data['title']}",
    ]
    if data.get("voice"):
        lines.append(f"Voice: {data['voice']}")
    answer = data["answer"] or {}
    answered = answer.get("items", {})
    if data.get("legacy"):
        lines.append("Transition request made by an older version: not displayable")
    else:
        for item in data["items"]:
            lines.append(f"Item {item['id']} ({item['select']}): {item['question']}")
            if "transition" in item:
                splices = ", ".join(f"{s:g}" for s in item["splices"])
                lines.append(f"  transition: {item['transition']}; splices (s): {splices}")
            for fact in item["facts"]:
                lines.append(f"  {fact['label']}: {fact['value']}")
            if "variants" in item:
                names = [v.get("label", v["media"]) for v in item["variants"]]
                lines.append(f"  variants: {', '.join(names)}")
            if "options" in item:
                lines.append(
                    "  options: " + ", ".join(f"{o['id']} ({o['text']})" for o in item["options"])
                )
            entry = answered.get(item["id"])
            if entry is None:
                continue
            if entry["skipped"]:
                lines.append("  answer: skipped")
            else:
                chosen = entry.get("chosen_labels", entry["chosen"])
                lines.append(f"  answer: {', '.join(chosen) or 'no choice'}")
            if entry.get("other"):
                lines.append(f"  other: {entry['other']}")
            for label, defects in entry.get("defects_by_label", {}).items():
                lines.append(f"  defects of {label}: {', '.join(defects)}")
            if entry.get("remark"):
                lines.append(f"  remark: {entry['remark']}")
    if data["answer"] is None:
        lines.append("Not answered yet")
    else:
        if "decision" in answer:
            lines.append(f"Decision: {answer['decision']}")
        lines.append(f"Answered at {answer['submitted_at']}")
    if data["closed_at"]:
        lines.append(f"Closed at {data['closed_at']}")
    return "\n".join(lines)


def _run_show(args: argparse.Namespace) -> int:
    project = _project(args)
    store = RequestStore(project)
    request = store.load(args.id)
    data = show_data(store, request)
    if store.is_hidden(request):
        where = spoilers.write_private(project, request.volume, data)
        if args.json:
            _json(
                {
                    "id": request.id,
                    "kind": request.kind,
                    "state": data["state"],
                    "volume": request.volume,
                    "hidden": True,
                    "details_file": where,
                }
            )
        else:
            print(
                f"{request.id}  {request.kind}  {data['state']}  {request.volume or '-'}: "
                f"past read_up_to, details in {where}"
            )
        return 0
    if args.json:
        _json(data)
    else:
        print(format_show(data))
    return 0


def _run_wait(args: argparse.Namespace) -> int:
    store = RequestStore(_project(args))
    request = store.load(args.id)
    deadline = None if args.timeout is None else time.monotonic() + args.timeout
    while True:
        state = store.state(store.load(request.id))
        if store.answer_ungated(request.id) is not None:
            print(f"{request.id}: answered")
            return 0
        if state == "closed":
            raise ReviewError("this request was closed without an answer")
        if store.is_hidden(request):
            # made before read_up_to moved: the page shows nothing of it, so nobody answers it
            # there; waiting would be for ever
            print(
                f"{request.id}: hidden on the page (its volume is past read_up_to and it is "
                "not anonymous): ask the owner in chat, then close it",
                file=sys.stderr,
            )
            return EXIT_HIDDEN
        if deadline is not None and time.monotonic() >= deadline:
            print(f"{request.id}: timeout, not answered yet", file=sys.stderr)
            return EXIT_TIMEOUT
        pause = POLL_SECONDS
        if deadline is not None:
            pause = max(0.0, min(pause, deadline - time.monotonic()))
        time.sleep(pause)


def _run_close(args: argparse.Namespace) -> int:
    store = RequestStore(_project(args))
    store.close(args.id)
    print(f"{args.id}: closed")
    return 0


def _seconds(text: str) -> float:
    try:
        value = float(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"expected a number of seconds, got {text!r}") from None
    if not math.isfinite(value) or value < 0:
        raise argparse.ArgumentTypeError(f"expected a number of seconds >= 0, got {text!r}")
    return value


# -- fullcast remarks -------------------------------------------------------------------------


def _run_remarks_list(args: argparse.Namespace) -> int:
    project = _project(args)
    rows = []
    places = []
    for remark in RemarkLog(project).pending():
        if not isinstance(remark.get("volume"), str) or not remark["volume"]:
            continue  # a line edited by hand that names no volume: nothing to act on
        row = dict(remark)
        if "voice" in remark and "chapter" not in remark:  # a remark on a voice (Voices tab)
            place = f"{row['volume']} voice {row['voice']}"
        else:  # a remark on a take: did that take change since (made again from the page)?
            place = f"{row['volume']} {row.get('chapter')} {row.get('segment_id')}"
            row["take_changed"] = take_changed(project, remark)
            if row["take_changed"]:
                place += " [the take was made again since this remark: hear it as it is now]"
            if doubts := doubts_of(remark):
                place += f" [take not certain: {'; '.join(DOUBTS[d] for d in doubts)}]"
        if spoilers.is_hidden(project, remark.get("volume")):
            row.pop("text", None)
            if "voice" in row:  # a voice's name is story information too
                row.pop("voice")
                place = f"{row['volume']} a voice"
            row["text_file"] = spoilers.write_private(project, remark.get("volume"), remark)
        rows.append(row)
        places.append(place)
    if args.json:
        _json(rows)
        return 0
    if not rows:
        print("no remark pending")
    for row, place in zip(rows, places, strict=True):
        where = f"{row['id']}  {place}"
        if "text_file" in row:
            print(f"{where}: past read_up_to, text in {row['text_file']}")
        else:
            print(f"{where}: {row['text']}")
    return 0


def _run_remarks_at(args: argparse.Namespace) -> int:
    from fullcast.assembly import book_time

    project = _project(args)
    volume = args.volume
    seconds = book_time.parse_time(args.time)
    if args.note is not None and project.is_restricted(volume):
        raise ReviewError(
            "{where}: past read_up_to: no remark can be left there, in the page or here",
            where=PurePosixPath(volume),
        )
    book = book_time.read_book(project, volume)
    place = book.at(seconds)
    take = place.take
    number = f"take {take.index + 1} of {place.takes}"
    part = f", part {take.part[0]} of {take.part[1]} of its line" if take.part else ""
    print(
        f"{volume} at {book_time.clock(seconds)}: chapter {place.chapter}, "
        f"at {book_time.clock(place.at)} in it"
    )
    print(f"{number}{part}, segment(s) {' '.join(take.segments)}, key {take.key}")
    if not project.is_restricted(volume):
        voice, text = book_time.words_of(project, volume, place.chapter, take.segments)
        print(f"voice: {voice or 'unknown'}")
        print(f"text: {text or '(not found in the annotation)'}")
        print(
            f"page: #/volume/{volume}/takes/{place.chapter} (to add to the address of the page, "
            f"after the port and the slash), then {number}"
        )
    if place.approximate:
        print("note: an opening or an ending with music: which of its takes is a guess")
    elif not place.inside:
        print("note: no take is said at that instant (a silence, or music alone): the nearest one")
    if book.older:
        print("note: the book is older than its chapters: the answer is that of the chapters as "
              "they are now")  # fmt: skip
    elif not book.made:
        print("note: no book of this volume here: the answer is that of its chapters")
    if args.note is not None:
        remark = RemarkLog(project).add_on_take(
            volume, place.chapter, take, args.note, take.part, book_time.doubts(book, place)
        )
        print(f"remark: {remark}")
    return 0


def _run_remarks_bookmarks(args: argparse.Namespace) -> int:
    from fullcast.assembly.book_time import clock
    from fullcast.review.bookshelf import read_bookmarks

    project = _project(args)
    log = RemarkLog(project)
    reading = read_bookmarks(project, log.bookmarks())
    if reading.found and not args.dry_run:
        log.add_bookmarks([(f.bookmark, f.place, f.text, f.doubts) for f in reading.found])
    made = "to import (nothing written)" if args.dry_run else "imported"
    counts = [f"{len(reading.found)} {made}", f"{reading.known} imported before",
              f"{reading.others} in other books"]  # fmt: skip
    for count, what in ((reading.gone, "of items the server no longer gives"),
                        (reading.unclear, "of an item that holds several volumes"),
                        (reading.unreadable, "unreadable")):  # fmt: skip
        if count:
            counts.append(f"{count} {what}")
    print(f"{reading.total} bookmark(s): {', '.join(counts)}")
    for volume, count in reading.past_the_end.items():
        print(f"{volume}: {count} bookmark(s) past the end of the book, left out")
    for volume, count in reading.unplaced.items():
        print(f"{volume}: {count} bookmark(s) left out, for its chapters are not all assembled")
    for volume, book in reading.books.items():
        if book.older:
            print(f"{volume}: the book is older than its chapters: the takes are those of the "
                  "chapters as they are now")  # fmt: skip
        elif not book.made:
            print(f"{volume}: no book of this volume here: the takes are those of its chapters")
    for found in reading.found:
        place = found.place
        line = (f"{place.volume} at {clock(place.time)}: chapter {place.chapter}, "
                f"take {place.take.index + 1} of {place.takes}")  # fmt: skip
        if place.approximate:
            line += " (a guess: an opening or an ending with music)"
        elif not place.inside:
            line += " (the nearest: none is said then)"
        if REMADE_BOOK in found.doubts:
            line += f" (not certain: {DOUBTS[REMADE_BOOK]})"
        if project.is_restricted(place.volume):
            print(f"{line}: past read_up_to, title hidden")
        else:
            print(f"{line}: {found.title or '(no title)'}")
    return 0


def _run_remarks_done(args: argparse.Namespace) -> int:
    RemarkLog(_project(args)).mark_done(args.id)
    print(f"{args.id}: done")
    return 0


def register(subparsers: Any) -> None:
    """Register ``fullcast request`` and ``fullcast remarks``."""
    parser = subparsers.add_parser(
        "request", help="ask the owner to hear or decide something in the page; read the answer"
    )
    steps = parser.add_subparsers(dest="step", metavar="<step>", required=True)
    new = steps.add_parser("new", help="check a request file and make the request (prints its id)")
    new.add_argument("file", help="the request, a UTF-8 JSON file (skills/reference/formats.md)")
    new.set_defaults(handler=_run_new)
    listing = steps.add_parser("list", help="every request, oldest first")
    which = listing.add_mutually_exclusive_group()
    which.add_argument("--open", action="store_true", help="only those waiting for an answer")
    which.add_argument("--answered", action="store_true", help="only those answered, not closed")
    listing.add_argument("--json", action="store_true", help="machine-readable output")
    listing.set_defaults(handler=_run_list)
    show = steps.add_parser("show", help="a request and its answer, with the key once answered")
    show.add_argument("id", help="the request id")
    show.add_argument("--json", action="store_true", help="machine-readable output")
    show.set_defaults(handler=_run_show)
    wait = steps.add_parser(
        "wait",
        help=f"wait until a request is answered (exit code {EXIT_HIDDEN} at once for one the "
        "page hides: ask in chat)",
    )
    wait.add_argument("id", help="the request id")
    wait.add_argument(
        "--timeout",
        type=_seconds,
        help=f"give up after this many seconds (exit code {EXIT_TIMEOUT}); default: no limit",
    )
    wait.set_defaults(handler=_run_wait)
    close = steps.add_parser("close", help="mark a request done with; it takes no more answers")
    close.add_argument("id", help="the request id")
    close.set_defaults(handler=_run_close)
    for step in (new, listing, show, wait, close):
        step.add_argument("--project", help="project folder (default: search upwards from here)")

    remarks = subparsers.add_parser("remarks", help="the remarks left on takes and voices")
    rsteps = remarks.add_subparsers(dest="step", metavar="<step>", required=True)
    rlist = rsteps.add_parser("list", help="the remarks not marked done, oldest first")
    rlist.add_argument("--json", action="store_true", help="machine-readable output")
    rlist.set_defaults(handler=_run_remarks_list)
    at = rsteps.add_parser(
        "at", help="the take heard at an instant of the finished book, and a remark to leave on it"
    )
    at.add_argument("volume", help="the volume, such as vol03")
    at.add_argument("time", help="the instant of the book: 1:02:03, 62:03, 3723 or 1h02m03")
    at.add_argument("--note", metavar="TEXT", help="leave this remark on the take")
    at.set_defaults(handler=_run_remarks_at)
    bookmarks = rsteps.add_parser(
        "bookmarks", help="make remarks of the bookmarks left in Audiobookshelf while listening"
    )
    bookmarks.add_argument(
        "--dry-run", action="store_true", help="show what would be imported, write nothing"
    )
    bookmarks.set_defaults(handler=_run_remarks_bookmarks)
    done = rsteps.add_parser("done", help="mark a remark dealt with")
    done.add_argument("id", help="the remark id")
    done.set_defaults(handler=_run_remarks_done)
    for step in (rlist, at, bookmarks, done):
        step.add_argument("--project", help="project folder (default: search upwards from here)")
