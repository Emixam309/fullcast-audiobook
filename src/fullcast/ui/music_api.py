"""The routes of the Music tab: the library of tracks, the transitions waiting to be heard, and
the music of a volume's chapters.

- ``GET /api/music/library``: ``{"counts": {...}, "tracks": [...]}``, a line per track
  (``library_view``), with two booleans of ``music/music.toml``: ``transitions`` (the plans
  take some) and ``ask_sheets`` (the owner describes the tracks);
- ``GET /api/music/to-listen``: the open ``transition`` requests the page may show, by track;
- ``POST /api/music/record``: start ``fullcast music record`` (file the submitted answers);
  409 ``another_running`` while a production of the work is at work;
- ``GET /api/volumes/<volume>/music``: per chapter, the state of its plan (``none``,
  ``written``: its check has an error, ``checked``, ``rendered``: its mix is fresh, ``stale``),
  coverage, length, counts of warnings and errors and each of them (its code, the cue it is
  about), cues (track, label, start, end and splices in the mix, kinds of its transitions and
  the state of the worst of them, sung or not, way of ending) and extracts to hear again (what
  each is of, ``music_places``); a chapter of ``music/bookends.toml`` has its kind in
  ``bookend`` (``opening``, ``quote``, ``ending``), its state by its part of the bookends plan
  (``silent``: a quote, which has no music) and the code of its first error in ``problem``;
  through ``views.volume_view``, so a volume past the
  boundary gets counts only (chapters, bookends among them, plans, mixes, fresh mixes);
- ``POST /api/volumes/<volume>/music/render`` (``{"chapter": "07"}``): start ``fullcast music
  render <volume> <chapter>``; 409 ``another_running`` as above.

**A filter by convention.** These routes are not by volume, so ``views.volume_view`` cannot
guard them. Each track's line is first built of numbers, booleans and fixed words only (its
id and the state of its analysis as ``Label``) and passes ``views.counts_only``; then two
values are added: ``label``, made by ``music.labels.track_label`` (the titles rule), and
``url``, the address of its canonical decoding. Each line also says, by a number, its collection
(``collection``, 0: none): the folder that directly holds its file under a ``[[tracks]]`` entry
of ``music/music.toml``. A collection's name (that folder's path below the entry, else the
entry's own name) is sent only when every one of its tracks may show its title, else ``null``.
Nothing else of the track is sent: never a full path, a file name, any other folder name, a
sheet's text, a plan's ``why``. Its tests are route by route
(``tests/ui/test_music_leaks.py``); read it as such.
"""

from __future__ import annotations

import os
import re
import threading
from collections.abc import Callable, Iterable, Mapping, Sequence
from pathlib import Path, PureWindowsPath
from typing import Any

from fullcast.media.files import natural_order
from fullcast.music import paths
from fullcast.music.analysis import is_current, load_analysis
from fullcast.music.bookends import bookend_chapters, bookends_digest, parts_of
from fullcast.music.check import Finding, check_bookends, check_chapter, has_errors
from fullcast.music.jobs import cited
from fullcast.music.labels import detail_open, track_label
from fullcast.music.library import Library, Track, load_library
from fullcast.music.mixes import MixInfo, is_fresh, read_mix
from fullcast.music.paths import MusicError
from fullcast.music.plans import Cue, load_plan, plan_digest, planned_chapters
from fullcast.music.registry import Registry, current, load_registry, status
from fullcast.music.settings import Settings, asks_descriptions, load_settings
from fullcast.music.sheets import load_sheet, load_sheets
from fullcast.project import Project
from fullcast.review.requests import RequestStore
from fullcast.spoilers import Label
from fullcast.text.chapters import volume_chapters
from fullcast.ui import jobs, music_places, views
from fullcast.ui.requests_api import _answered, _namer, _read, _view
from fullcast.ui.routing import ApiError, Reply, Request, route

# the field names of these views beyond ``vocabulary.FIELDS``
LIBRARY_FIELDS = ("counts", "id", "analysis", "sheet", "sung", "to_listen", "to_relisten",
                  "uses", "analyzed", "with_sheet", "collection", "by_ai",
                  "transitions", "ask_sheets")  # fmt: skip
ANALYSIS_STATES = ("none", "full", "manual", "degraded")
# the restricted Volume part's field names (``volume_view(fields=...)``)
VOLUME_FIELDS = ("chapters", "bookends", "plans", "mixed", "fresh")
# the finding a bookend is told by when it has several: what must be put right first
FIRST_PROBLEMS = ("bookend_track_unknown", "bookends_plan_missing", "bookends_plan_stale")
RECORD_KEY = "music:record"
RENDER_KEY = "music:render"  # one remix at a time, of any volume
_CHAPTER = re.compile(r"[0-9]{1,4}")
UrlOf = Callable[[Path], "str | None"]
_start_lock = threading.Lock()


def _analysis_state(project: Project, track: Track) -> str:
    """``none`` (no analysis, or one of another decoding), else its mode."""
    try:
        found = load_analysis(project, track.id)
    except MusicError:
        return "none"
    if found is None or not is_current(found, track):
        return "none"
    mode = found.analyzer.mode
    return mode if mode in ANALYSIS_STATES else "none"


def _registry_counts(registry: Registry, library: Library) -> dict[str, dict[str, int]]:
    """Per track: transitions kept, refused, and kept ones to hear again."""
    found: dict[str, dict[str, int]] = {}
    for entry in registry.entries:
        for track_id in {entry.track, entry.to_track} - {None}:
            counts = found.setdefault(track_id, {"kept": 0, "refused": 0, "to_relisten": 0})
            if entry.state in ("kept", "refused"):
                counts[entry.state] += 1
            if status(entry, library) == "to_relisten":
                counts["to_relisten"] += 1
    return found


def _uses(project: Project) -> dict[str, int]:
    """How many cues of the plans of every volume cite each track (a plan that cannot be read
    counts nothing)."""
    found: dict[str, int] = {}
    folder = paths.plan_path(project, "vol01", "00").parent.parent  # music/plans/
    volumes = (
        [p.name for p in folder.iterdir() if p.is_dir() and views.is_volume_name(p.name)]
        if folder.is_dir()
        else []
    )
    for volume in volumes:
        for chapter in planned_chapters(project, volume):
            try:
                plan = load_plan(project, volume, chapter)
            except MusicError:
                continue
            for cue in plan.cues if plan else ():
                found[cue.track] = found.get(cue.track, 0) + 1
    return found


def _root(text: str) -> str:
    """A ``[[tracks]]`` path as ``music add`` reads it (absolute, forward slashes), folded."""
    text = text.replace("\\", "/").rstrip("/")
    if not (PureWindowsPath(text).is_absolute() or text.startswith("/")):
        text = Path(os.path.abspath(text)).as_posix()
    return text.casefold()


def _collections(settings: Settings, library: Library) -> list[tuple[str, list[str]]]:
    """The folders that directly hold the tracks' files, each as its name and its tracks, in the
    order of the ``[[tracks]]`` entries above them, then by name. A track is in one: that of its
    first file under an entry."""
    roots = [_root(source.path) for source in settings.tracks]
    found: dict[tuple[int, str], tuple[str, list[str]]] = {}
    for track in library.tracks:
        for file in track.files:
            path = file.path.casefold()
            number = next((n for n, root in enumerate(roots, 1)
                           if path == root or path.startswith(root + "/")), 0)  # fmt: skip
            if not number:
                continue
            below = file.path.split("/")[roots[number - 1].count("/") + 1 : -1]
            entry = settings.tracks[number - 1].path.replace("\\", "/").rstrip("/")
            name = " / ".join(below) or entry.rsplit("/", 1)[-1]
            key = (number, "/".join(below).casefold())
            found.setdefault(key, (name, []))[1].append(track.id)
            break
    order = sorted(found, key=lambda key: (key[0], natural_order(found[key][0]), key[1]))
    return [found[key] for key in order]


def _collection_names(
    project: Project, settings: Settings, collections: list[tuple[str, list[str]]]
) -> list[dict[str, Any]]:
    """Every collection: its number and its name, the name only when each of its tracks may
    show its title."""
    found = []
    for number, (name, members) in enumerate(collections, 1):
        open_ = all(detail_open(project, settings, m) for m in members)
        found.append({"number": number, "label": name if open_ else None})
    return found


def _open_transitions(project: Project) -> list[Any]:
    """The open ``transition`` requests the page may show, oldest first."""
    store = RequestStore(project)
    found = []
    for request_id in store.ids():
        request = _read(store, request_id)
        if request is None or request.kind != "transition" or request.legacy:
            continue
        if store.is_hidden(request) or store.state(request) != "open":
            continue
        if not _answered(store, request):
            found.append(request)
    return found


def _waiting(project: Project) -> dict[str, int]:
    """Per track: the transitions of the open requests the page may show."""
    found: dict[str, int] = {}
    for request in _open_transitions(project):
        for item in request.items:
            label = item.variants[0].label if item.variants else ""
            track_id = label.split()[0] if label else ""
            found[track_id] = found.get(track_id, 0) + 1
    return found


def library_view(project: Project, url_of: UrlOf | None = None) -> dict[str, Any]:
    """The library as the page may see it (module docstring). ``url_of(path)``: the address
    of a decoding (None: no address)."""
    library = load_library(project)
    settings = load_settings(project)
    try:
        sheets = load_sheets(project)
    except MusicError:
        sheets = {}
    try:
        registry = load_registry(project)
    except MusicError:
        registry = Registry()
    counted = _registry_counts(registry, library)
    uses = _uses(project)
    waiting = _waiting(project)
    collections = _collections(settings, library)
    collection_of = {
        member: number for number, (_, members) in enumerate(collections, 1) for member in members
    }
    lines: list[dict[str, Any]] = []
    for track in library.tracks:
        sheet = sheets.get(track.id)
        made = counted.get(track.id, {})
        line = {
            "id": Label(track.id),
            "seconds": track.seconds,
            "analysis": Label(_analysis_state(project, track)),
            "sheet": sheet is not None,
            "by_ai": sheet is not None and sheet.described_by == "ai",
            "sung": sheet is not None and sheet.vocals == "sung",
            "kept": made.get("kept", 0),
            "refused": made.get("refused", 0),
            "to_listen": waiting.get(track.id, 0),
            "to_relisten": made.get("to_relisten", 0),
            "uses": uses.get(track.id, 0),
            "collection": collection_of.get(track.id, 0),
        }
        lines.append(line)
    counts = {
        "tracks": len(lines),
        "analyzed": sum(line["analysis"] != "none" for line in lines),
        "degraded": sum(line["analysis"] == "degraded" for line in lines),
        "with_sheet": sum(line["sheet"] for line in lines),
        "by_ai": sum(line["by_ai"] for line in lines),
        "sung": sum(line["sung"] for line in lines),
    }
    chosen = {"transitions": settings.plans.transitions,
              "ask_sheets": asks_descriptions(project, settings)}  # fmt: skip
    views.counts_only({"counts": counts, "tracks": lines, **chosen}, "music",
                      fields=LIBRARY_FIELDS)  # fmt: skip
    for line, track in zip(lines, library.tracks, strict=True):
        line["label"] = track_label(project, settings, track)  # the one text of a line
        decoded = paths.decoded_path(project, track.id)
        line["url"] = (url_of(decoded) if url_of and track.decoded is not None
                       and decoded.is_file() else None)  # fmt: skip
    names = _collection_names(project, settings, collections)
    return {"counts": counts, "collections": names, "tracks": lines, **chosen}


@route("GET", "/api/music/library")
def get_library(http: Request) -> dict[str, Any]:
    project = http.project

    def url_of(path: Path) -> str | None:  # a track alone carries no text: no volume
        return http.app.media_url(path, volume=None, anonymous=True)

    if not paths.has_music(project):
        return {"counts": {"tracks": 0, "analyzed": 0, "degraded": 0, "with_sheet": 0,
                           "sung": 0}, "collections": [], "tracks": []}  # fmt: skip
    try:
        return library_view(project, url_of)
    except MusicError:
        raise ApiError(409, "music_unreadable") from None


@route("GET", "/api/music/to-listen")
def get_to_listen(http: Request) -> dict[str, Any]:
    """The open transition requests by track, each as the Requests tab sees it: its items
    (the tracks named by ``track_label``) and its draft."""
    project = http.project
    store = RequestStore(project)
    name = _namer(project)
    tracks: dict[str, dict[str, Any]] = {}
    for request in _open_transitions(project):
        view = _view(http, store, request, name)
        if view is None:
            continue
        track = view.get("track") or {"id": "", "label": ""}
        folder = tracks.setdefault(track["id"], {**track, "requests": []})
        folder["requests"].append({"id": view["id"], "items": view["items"],
                                   "draft": view.get("draft")})  # fmt: skip
    return {"tracks": list(tracks.values())}


def _check_music(project: Project, args: list[str]) -> None:
    """``fullcast music record``, or ``fullcast music render <volume> <chapter>`` for a
    volume of the work and a chapter in digits (the arguments after ``music``)."""
    if args == ["record"]:
        return
    if (len(args) == 3 and args[0] == "render" and args[1] in views.known_volumes(project)
            and _CHAPTER.fullmatch(args[2])):  # fmt: skip
        return
    raise ValueError("music takes record, or render with a volume and a chapter")


jobs.allow("music", _check_music)


@route("POST", "/api/music/record")
def post_record(http: Request) -> Reply:
    project = http.project
    with _start_lock:  # two clicks at once: one start
        found = views.work_at_work(project)
        if found is not None:
            return Reply(409, {"error": "another_running", **found})
        if jobs.running(project, RECORD_KEY) is not None:
            return Reply(409, {"error": "already_running"})
        try:
            jobs.start(project, ["music", "record"], key=RECORD_KEY)
        except (jobs.JobRefused, OSError) as error:
            from fullcast.ui.server import report_internal

            report_internal(project, error)
            raise ApiError(500, "start_failed") from None
    return Reply(202, {"started": True})


# -- the Volume part --------------------------------------------------------------------------


def _known(project: Project, volume: str) -> str:
    if not (views.is_volume_name(volume) and volume in views.known_volumes(project)):
        raise ApiError(404, "unknown_volume")
    return volume


def _bookends(project: Project, volume: str) -> dict[str, str]:
    """``{chapter: kind}`` of the volume's bookends; none when their file cannot be read."""
    try:
        return bookend_chapters(project, volume)
    except MusicError:
        return {}


def _chapters(project: Project, volume: str, bookends: Iterable[str]) -> list[str]:
    """The chapters read of ``volume``, those with a plan and its bookends (one not written yet
    too), in number order."""
    try:
        read = volume_chapters(project, volume)
    except (MusicError, ValueError, OSError):
        read = []
    found = set(read) | set(planned_chapters(project, volume)) | set(bookends)
    return sorted(found, key=lambda n: (int(n), n) if n.isdigit() else (1 << 30, n))


def _mix(project: Project, volume: str, chapter: str) -> tuple[MixInfo | None, bool, bool]:
    """The chapter's mix (None when absent or unreadable), whether one exists, whether it is
    fresh."""
    try:
        info = read_mix(project, volume, chapter)
    except MusicError:
        return None, True, False
    if info is None:
        return None, False, False
    try:
        return info, True, is_fresh(project, volume, chapter)
    except MusicError:
        return info, True, False


def _judged(line: dict[str, Any], findings: Sequence[Finding] | None, exists: bool,
            fresh: bool) -> None:  # fmt: skip
    """Put in ``line`` its state, its counts of findings (None: they could not be made) and each
    of them by its code; the cue it is about by its place in the plan, never its name."""
    line["errors"] = 1 if findings is None else sum(f.level == "error" for f in findings)
    line["warnings"] = 0 if findings is None else sum(f.level == "warning" for f in findings)
    line["findings"] = [{"level": f.level, "code": f.code, "cue": f.cue} for f in findings or ()]
    if findings is None or has_errors(findings):
        line["plan"] = "written"
    else:
        line["plan"] = "rendered" if fresh else ("stale" if exists else "checked")


def _bookend_findings(project: Project, volume: str,
                      bookends: Mapping[str, str]) -> list[Finding] | None:  # fmt: skip
    try:
        return check_bookends(project, volume, list(bookends)) if bookends else []
    except (MusicError, ValueError, OSError):
        return None


def _bookend_state(project: Project, volume: str, chapter: str, kind: str,
                   findings: list[Finding] | None, url_of: UrlOf) -> dict[str, Any]:  # fmt: skip
    """The line of a bookend: as a chapter's, its music being its part of the bookends plan.
    ``findings``: those of the volume's bookends; one without a chapter is of the bookends plan,
    so of each of them that has music."""
    music = kind != "quote"
    if findings is not None:
        findings = [f for f in findings if f.chapter == chapter or (music and f.chapter is None)]
    line: dict[str, Any] = {"chapter": chapter, "bookend": kind, "coverage": None,
                            "seconds": None, "cues": []}  # fmt: skip
    info, exists, fresh = _mix(project, volume, chapter) if music else (None, False, False)
    _judged(line, findings, exists, fresh)
    for finding in line["findings"]:
        finding["cue"] = None  # one track: nothing to point at
    codes = [f.code for f in findings or () if f.level == "error"]
    line["problem"] = next((c for c in (*FIRST_PROBLEMS, *codes) if c in codes), None)
    if not music and line["plan"] == "checked":
        line["plan"] = "silent"
    if info is not None:
        line["coverage"] = info.coverage
    try:  # a plan made from other settings may name another track than the one set now
        parts = () if line["problem"] in FIRST_PROBLEMS else parts_of(project, volume, chapter)
        same = info is not None and info.source["bookends_sha256"] == bookends_digest(
            project, volume, chapter)  # fmt: skip
    except MusicError:
        parts, same = (), False
    mixed = {c["id"]: c for c in info.cues} if info is not None and same else {}
    if mixed:
        line["seconds"] = info.seconds
    for part in parts:  # played whole, to its last sample
        line["cues"].append(_cue(project, part["track"], mixed.get(part["kind"]), info,
                                 "track_end"))  # fmt: skip
    line["relisten"] = _relisten(project, volume, chapter, url_of, info, None, bool(mixed))
    return line


def _named(project: Project, ident: str) -> str:
    """A track's label under the titles rule."""
    track = next((t for t in load_library(project).tracks if t.id == ident), None)
    return track_label(project, load_settings(project), track) if track else ident


def _cue(project: Project, ident: str, mixed: Mapping[str, Any] | None, info: MixInfo | None,
         end: str) -> dict[str, Any]:  # fmt: skip
    """A cue's line; its track is named under the titles rule. ``mixed``: the same cue in the
    mix, None when the mix does not have it."""

    def seconds(key: str) -> float | None:
        value = mixed.get(key) if mixed else None
        return round(value / info.rate, 2) if info and isinstance(value, int) else None

    try:
        sung = load_sheet(project, ident).vocals == "sung"
    except MusicError:
        sung = False
    return {"track": ident, "label": _named(project, ident), "start_s": seconds("start_sample"),
            "end_s": seconds("end_sample"), "splices": [], "taken": [], "kept": None,
            "sung": sung, "end": end}  # fmt: skip


# the states of a cue's transitions, the one to be said first when it has several
KEPT_STATES = ("not_kept", "to_relisten", "to_verify", "ok")


def _taken(cue: Cue, entries: Mapping[str, Any], registry: Registry,
           library: Library) -> tuple[list[str], str | None]:  # fmt: skip
    """The kinds of the transitions heard in a cue, in their order (how it enters, its path, a
    stop; the crossing into the next cue is that one's), and the state of the worst of all those
    it cites (None: it cites none)."""
    kinds, states = [], set()
    if cue.enter != "start":
        entry = entries.get(cue.enter)
        kinds.append("cross" if entry is not None and entry.kind == "cross" else "enter")
    for ident in cited(cue):
        entry = current(registry, ident) if ident in entries else None
        states.add("not_kept" if entry is None else status(entry, library))
        if entry is not None and ident in cue.path:
            kinds.append("to_ending" if entry.to_ending else entry.kind)
    if cue.end.how == "stop":
        kinds.append("stop")
    return kinds, next((s for s in KEPT_STATES if s in states), None)


def _plan_state(project: Project, volume: str, chapter: str, url_of: UrlOf) -> dict[str, Any]:
    """A chapter's state, coverage, findings, cues and extracts; never a ``why``, a cue's name or
    a plan's notes."""
    line: dict[str, Any] = {"chapter": chapter, "plan": "none", "coverage": None,
                            "seconds": None, "warnings": 0, "errors": 0, "findings": [],
                            "cues": [], "relisten": []}  # fmt: skip
    if not paths.plan_path(project, volume, chapter).is_file():
        line["relisten"] = _relisten(project, volume, chapter, url_of)
        return line
    try:
        findings = check_chapter(project, volume, chapter)
    except MusicError:
        findings = None
    info, exists, fresh = _mix(project, volume, chapter)
    _judged(line, findings, exists, fresh)
    try:
        plan = load_plan(project, volume, chapter)
        registry = load_registry(project)
    except MusicError:
        plan, registry = None, Registry()
    order = {cue.id: number for number, cue in enumerate(plan.cues)} if plan else {}
    for finding in line["findings"]:
        finding["cue"] = order.get(finding["cue"])
    entries = {entry.id: entry for entry in registry.entries}
    found, same = None, False
    if info is not None:
        line["coverage"] = info.coverage
        # the mix of this very plan, whatever else made it out of date: its places are the ones
        # heard; of another plan, only its extracts are told
        same = plan is not None and info.source["plan_sha256"] == plan_digest(
            project, volume, chapter)  # fmt: skip
        found = music_places.places(info, entries, {c.id: c for c in plan.cues} if same else {})
    mixed = {c["id"]: c for c in info.cues} if info is not None and same else {}
    if mixed:
        line["seconds"] = info.seconds
    library = load_library(project)
    for cue in plan.cues if plan is not None else ():
        shown = _cue(project, cue.track, mixed.get(cue.id), info, cue.end.how)
        shown["taken"], shown["kept"] = _taken(cue, entries, registry, library)
        line["cues"].append(shown)
    early = next((c for c in mixed.values() if c["kind"] == "ending_start"), None)
    if early is not None:  # laid by the bookends plan under the last lines
        line["cues"].append(_cue(project, early["track"], early, info, "ending"))
    if mixed and len(line["cues"]) == len(info.cues):
        for place in found or ():
            if place.kind in ("splice", *music_places.SPLICED):
                line["cues"][place.cue]["splices"].append(round(place.at / info.rate, 2))
    line["relisten"] = _relisten(project, volume, chapter, url_of, info, found, bool(mixed))
    return line


def _relisten(project: Project, volume: str, chapter: str, url_of: UrlOf,
              info: MixInfo | None = None, found: Sequence[music_places.Place] | None = None,
              same: bool = False) -> list[dict[str, Any]]:  # fmt: skip
    """The extracts written with the chapter's mix: the name and the address of each, and, when
    it can be told, what it is of (``music_places``): its kind, its track, the instant in the
    chapter, where that falls in the extract and the extract's length. ``cue``: its place among
    the cues shown, when those are the mix's (``same``)."""
    folder = paths.relisten_dir(project, volume, chapter)
    files = sorted(p for p in folder.iterdir() if p.is_file()) if folder.is_dir() else []
    told = music_places.extracts(info, [p.name for p in files], found) if info else {}
    lines = []
    for path in files:
        line: dict[str, Any] = {"name": path.name, "url": url_of(path)}
        place = told.get(path.name)
        if place is not None and info is not None:
            track = str(info.cues[place.cue]["track"])
            at, length = music_places.window(info, place) or (None, None)
            line |= {"kind": place.kind, "track": track, "label": _named(project, track),
                     "cue": place.cue if same else None, "mark_s": at, "seconds": length,
                     "at_s": None if place.at is None else round(place.at / info.rate, 2),
                     }  # fmt: skip
        lines.append(line)
    return lines


def volume_music(project: Project, volume: str, url_of: UrlOf) -> dict[str, Any]:
    """The Volume part: per chapter for a volume read, counts only past the boundary."""

    def readable() -> dict[str, Any]:
        chapters = []
        bookends = _bookends(project, volume)
        findings = _bookend_findings(project, volume, bookends)
        for chapter in _chapters(project, volume, bookends):
            kind = bookends.get(chapter)
            own = kind == "quote" and paths.plan_path(project, volume, chapter).is_file()
            if kind is None or own:  # a quote has music only by a plan of its own
                line = {**_plan_state(project, volume, chapter, url_of), "bookend": kind}
            else:
                line = _bookend_state(project, volume, chapter, kind, findings, url_of)
            chapters.append(line)
        return {"chapters": chapters}

    def restricted() -> dict[str, Any]:
        bookends = _bookends(project, volume)
        chapters = _chapters(project, volume, bookends)
        plans = set(planned_chapters(project, volume)) - set(bookends)
        mixes = [_mix(project, volume, c) for c in chapters]
        return {"chapters": len(chapters), "bookends": len(bookends), "plans": len(plans),
                "mixed": sum(m[1] for m in mixes), "fresh": sum(m[2] for m in mixes)}  # fmt: skip

    return views.volume_view(project, volume, readable, restricted, fields=VOLUME_FIELDS)


@route("GET", "/api/volumes/<volume>/music")
def get_volume_music(http: Request) -> dict[str, Any]:
    project = http.project
    volume = _known(project, http.params["volume"])
    if not paths.has_music(project):
        return views.volume_view(project, volume, lambda: {"chapters": []},
                                 lambda: {"chapters": 0}, fields=VOLUME_FIELDS)  # fmt: skip

    def url_of(path: Path) -> str | None:
        return http.app.media_url(path, volume=volume)

    try:
        return volume_music(project, volume, url_of)
    except MusicError:
        raise ApiError(409, "music_unreadable") from None


@route("POST", "/api/volumes/<volume>/music/render")
def post_render(http: Request) -> Reply:
    project = http.project
    volume = _known(project, http.params["volume"])
    chapter = http.body.get("chapter") if isinstance(http.body, dict) else None
    if not isinstance(chapter, str) or not _CHAPTER.fullmatch(chapter):
        raise ApiError(400, "bad_body")
    with _start_lock:
        found = views.work_at_work(project)
        if found is not None:
            return Reply(409, {"error": "another_running", **found})
        if jobs.running(project, RENDER_KEY) is not None:
            return Reply(409, {"error": "already_running"})
        try:
            jobs.start(project, ["music", "render", volume, chapter], key=RENDER_KEY)
        except (jobs.JobRefused, OSError) as error:
            from fullcast.ui.server import report_internal

            report_internal(project, error)
            raise ApiError(500, "start_failed") from None
    return Reply(202, {"started": True})
