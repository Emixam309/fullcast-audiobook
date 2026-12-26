"""``fullcast music``: the music of a work (skills/reference/music.md).

``init`` makes ``music/`` with its settings (``music/music.toml``) and a ``.gitignore`` that
leaves the lock out. It never rewrites a settings file that exists, and writes nothing in
``project.toml``; ``init --alone`` first makes a folder of no work one that holds music only
(``project.write_music_project``), where the steps of ``BOOK_STEPS`` are refused (``cli``).

``add`` takes tracks into the catalogue (``music/library.json``) by their content, then probes
the new ones in the worker (``music_probe``), through passing copies where the container cannot
mount them (``staging``). ``status`` gives the catalogue in numbers. Past the reading boundary,
neither prints a title, a file name nor a path unless the owner allowed that track's title
(``labels``); a worker's error text, which may hold a path, is then left out too.

``check`` reads the catalogue and checks the plans of the chapters (``fullcast.music.check``):
one line per finding, a total, exit code 1 when there is an error.

``render`` mixes the chapters of a volume that have a plan (``fullcast.music.render``), under
the volume lock of ``produce``: it is refused while a ``produce`` of the volume runs.

``recognize`` finds the tracks heard in the media items of a media source
(``fullcast.music.recognize``): one line of numbers per media item; ``--tolerant`` for hints,
``--confirm`` to have them heard.

``analyze`` writes the form of tracks to ``music/analysis/`` (``fullcast.music.analysis``), and
ends with the hints of the tracks asked (``fullcast.music.hints``);
``show`` gives one track: catalogue, sheet and form, its title, files and sheet text written to
``build/private/`` when the titles rule closes them.

``bookends`` writes a volume's bookend chapters, then its bookends plan, from
``music/bookends.toml`` (``fullcast.music.bookends``): chapter numbers and paths only on the screen.
"""

from __future__ import annotations

import argparse
import dataclasses
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from fullcast.music import budget, hints, paths, placing, sessions
from fullcast.music.budget import size_text as _size
from fullcast.music.labels import detail_open, track_label
from fullcast.music.library import (
    AUDIO_SUFFIXES,
    Added,
    Library,
    TrackFile,
    add_files,
    load_library,
    replace_track,
    update_library,
)
from fullcast.music.paths import MusicError
from fullcast.music.settings import (
    DEFAULT_SETTINGS,
    Settings,
    asks_descriptions,
    load_settings,
)
from fullcast.music.staging import copied_sha256, each_batch, mode_of, sha256_of
from fullcast.project import Project, find_root, write_music_project
from fullcast.spoilers import atomic_write_text, volume_number

GITIGNORE = ".lock\n"
BOOK_STEPS = ("render", "recognize", "brief", "pin", "bookends")  # they need a book


def _project(args: argparse.Namespace) -> Project:
    return Project.load(args.project) if args.project else Project.find()


def _run_init(args: argparse.Namespace) -> int:
    if args.alone is not None:
        project = Project.load(write_music_project(args.alone))
        print(f"created {project.config_path}: this folder holds music only")
    elif not args.project and find_root(Path.cwd().resolve()) is None:
        raise MusicError(
            "no project.toml in this folder or any parent folder; for a folder of music "
            "without a book, run: fullcast music init --alone"
        )
    else:
        project = _project(args)
    settings = paths.settings_path(project)
    shown = paths.relative(project, settings)
    if settings.exists():
        print(f"{shown} already exists: left as it is")
    else:
        atomic_write_text(settings, DEFAULT_SETTINGS)
        print(f"created {shown}: name the folders of your tracks there ([[tracks]])")
    ignore = paths.music_dir(project) / ".gitignore"
    if not ignore.exists():
        atomic_write_text(ignore, GITIGNORE)
        print(f"created {paths.relative(project, ignore)}")
    return 0


def _duration(seconds: float) -> str:
    hours, rest = divmod(int(round(seconds)), 3600)
    return f"{hours}:{rest // 60:02d}:{rest % 60:02d}"


def _absolute(text: str | os.PathLike[str]) -> Path:
    return Path(os.path.abspath(text))


def _audio_files(project: Project, root: Path, number: int) -> list[Path]:
    """The track files of a file or a folder (and its subfolders), in name order. A folder
    that cannot be read stops the command; its path goes to the details only."""
    if root.is_file():
        return [root] if root.suffix.lower() in AUDIO_SUFFIXES else []
    errors: list[OSError] = []
    found = [Path(folder) / name
             for folder, _, names in os.walk(root, onerror=errors.append)
             for name in names if Path(name).suffix.lower() in AUDIO_SUFFIXES]  # fmt: skip
    if errors:
        raise MusicError(
            "path {number}: {count} folder(s) under it cannot be read",
            [str(e) for e in errors], project=project, number=number, count=len(errors),
        )  # fmt: skip
    return sorted(found, key=lambda p: p.as_posix().lower())


def _files_to_add(project: Project, given: list[str]) -> tuple[list[Path], list[str]]:
    """The track files under ``given`` (each once), and how to name what was not found."""
    files: dict[Path, None] = {}
    missing = []
    for number, text in enumerate(given, 1):
        root = _absolute(text)
        if not root.exists():
            missing.append(text if project.read_up_to is None else f"path {number}")
            continue
        files.update(dict.fromkeys(_audio_files(project, root, number)))
    return list(files), missing


def _with_probes(library: Library, results: dict[str, Any]) -> Library:
    for track in library.tracks:
        result = results.get(track.id)
        if result is None or not result.ok:
            continue
        data = result.data
        track = dataclasses.replace(
            track, title=data.title or None, album=data.album or None,
            seconds=data.seconds, codec=data.codec or None,
        )  # fmt: skip
        library = replace_track(library, track)
    return library


@dataclass
class _Adding:
    """One ``music add`` run, batch by batch (``staging.each_batch``): each batch's files are
    taken into the catalogue (one write), then the tracks never probed are probed, then their
    results written (a second write). The lock is held for the writes only."""

    project: Project
    sizes: dict[Path, int]  # every file to read, with its size
    same_share: float = 1.0  # [library] same_share
    trusted: dict[Path, str] = field(default_factory=dict)  # known path and size: its sha256
    outcomes: dict[Path, Added] = field(default_factory=dict)
    probes: dict[str, Any] = field(default_factory=dict)  # by track id
    unread: set[Path] = field(default_factory=set)
    unprinted: dict[str, str] = field(default_factory=dict)  # track id -> error code
    same: dict[str, int] = field(default_factory=dict)  # the counts of duplicates.apply
    seen: set[Path] = field(default_factory=set)  # files already through a batch
    printed: int = 0  # fingerprints made so far

    def work(self, session: Any, chosen: dict[Path, Path]) -> dict[Path, Any]:
        from fullcast.session import ItemResult

        self.seen.update(chosen)
        from fullcast.worker.protocol import MusicProbeItem

        results: dict[Path, Any] = {}
        entries: dict[Path, TrackFile] = {}
        for origin, read in chosen.items():
            if origin in self.trusted:
                continue
            sha = copied_sha256(self.project, read)  # a copy: the hash counted while copying
            if sha is None:
                try:
                    sha = sha256_of(origin)
                except OSError:
                    self.unread.add(origin)
                    results[origin] = ItemResult(str(origin), origin, error_code="missing_file",
                                                 error=f"{origin} cannot be read")  # fmt: skip
                    continue
            entries[origin] = TrackFile(origin.as_posix(), sha, self.sizes[origin])
        if entries:
            added: list[Added] = []

            def take_in(library: Library) -> Library:
                library, done = add_files(
                    library, list(entries.values()), exists=lambda p: Path(p).exists()
                )
                added[:] = done
                return library

            library = update_library(self.project, take_in)
            for origin, outcome in zip(entries, added, strict=True):
                self.outcomes.setdefault(origin, outcome)
        else:
            library = load_library(self.project)
        unprobed = {t.files[0].path: t.id for t in library.tracks if t.seconds is None}
        targets = {unprobed[o.as_posix()]: o for o in chosen
                   if o not in results and o.as_posix() in unprobed}  # fmt: skip
        if not targets:
            return self.fingerprint(session, chosen, results)
        items = [MusicProbeItem(tid, str(chosen[o])) for tid, o in targets.items()]
        done = {}
        for result in session.music_probe(items):
            results[targets[result.item]] = result
            done[result.item] = result
        self.probes.update(done)
        if any(r.ok for r in done.values()):
            update_library(self.project, lambda library: _with_probes(library, done))
        return self.fingerprint(session, chosen, results)

    def fingerprint(
        self, session: Any, chosen: dict[Path, Path], results: dict[Path, Any]
    ) -> dict[Path, Any]:
        """Fingerprint the tracks of ``chosen`` that have no fingerprint or no chroma and were
        probed, compared with every fingerprint and chroma known; then link the same
        recordings and propose the rest (``duplicates.apply``). A fingerprint the worker
        could not find takes the file's place in ``results``, so that the batch takes it
        again by its copy. If the matches cannot be applied (an error, a stop), the batch's
        fingerprints and chromas are removed: the next ``add`` makes and compares them
        again."""
        from fullcast.music import duplicates
        from fullcast.music.recognize import chroma_path, fingerprint_path
        from fullcast.worker.protocol import MusicFingerprintItem, MusicKnown

        library = load_library(self.project)
        first = {t.files[0].path: t for t in library.tracks}
        targets = {}
        for origin in chosen:
            track = first.get(origin.as_posix())
            failed = origin in results and not results[origin].ok
            if track is None or failed or track.seconds is None:
                continue
            if not (fingerprint_path(self.project, track.id).is_file()
                    and chroma_path(self.project, track.id).is_file()):  # fmt: skip
                targets[track.id] = origin
        if not targets:
            return results
        known = [MusicKnown(t.id, str(fingerprint_path(self.project, t.id)))
                 for t in library.tracks if t.id not in targets
                 and fingerprint_path(self.project, t.id).is_file()]  # fmt: skip
        items = [MusicFingerprintItem(tid, str(chosen[o]), str(fingerprint_path(self.project, tid)))
                 for tid, o in targets.items()]  # fmt: skip
        matches, close = {}, {}
        try:
            for result in session.music_fingerprint(items, known):
                if result.ok:
                    matches[result.item] = result.data.matches
                    close[result.item] = result.data.chroma_matches
                    self.unprinted.pop(result.item, None)
                else:
                    self.unprinted[result.item] = result.error_code or "failed"
                    if result.error_code == "missing_file":
                        results[targets[result.item]] = result
            counts = duplicates.apply(
                self.project, matches, same_share=self.same_share, chroma=close
            )
        except BaseException:  # not applied: made again and compared at the next add
            for track_id in targets:
                fingerprint_path(self.project, track_id).unlink(missing_ok=True)
                chroma_path(self.project, track_id).unlink(missing_ok=True)
            raise
        for key, count in counts.items():
            self.same[key] = count if key == "pending" else self.same.get(key, 0) + count
        self.printed += len(matches)
        print(f"fingerprints: {self.printed} made, {len(self.seen)} of {len(self.sizes)} "
              "files read")  # fmt: skip
        return results


def _run_add(args: argparse.Namespace) -> int:
    from fullcast.music import duplicates
    from fullcast.music.recognize import chroma_path, fingerprint_path
    from fullcast.music.sheets import load_sheets

    project = _project(args)
    settings = load_settings(project)
    load_sheets(project)  # a sheet refused stops add before anything is written
    given = list(args.paths) or [t.path for t in settings.tracks]
    if not given:
        print("nothing to add: name the folders of your tracks in music/music.toml "
              "([[tracks]]) or give them here")  # fmt: skip
        return 1
    files, missing = _files_to_add(project, given)
    for name in missing:
        print(f"not found: {name}")
    library = load_library(project)
    known: dict[tuple[str, int], str] = {}
    for track in library.tracks:
        for file in track.files:
            known[(file.path, file.size)] = file.sha256
    unprobed = {t.files[0].path for t in library.tracks if t.seconds is None
                or not fingerprint_path(project, t.id).is_file()
                or not chroma_path(project, t.id).is_file()}  # fmt: skip
    adding = _Adding(project, {}, settings.library.same_share)
    unread = 0
    for file in files:
        try:
            size = file.stat().st_size
        except OSError:
            unread += 1
            continue
        sha = known.get((file.as_posix(), size))
        if sha is None:
            adding.sizes[file] = size
        elif file.as_posix() in unprobed:  # known, unchanged, not probed, fingerprinted, chroma
            adding.sizes[file] = size
            adding.trusted[file] = sha
    left = len(files) - unread - len(adding.sizes)
    weight = _size(sum(adding.sizes.values()))
    print(f"{len(files)} files found: {len(adding.sizes)} to read ({weight}), "
          f"{left} known and unchanged left unread")  # fmt: skip
    if adding.sizes:
        each_batch(project, list(adding.sizes), mode_of(settings),
                   sessions.default_session(), adding.work)  # fmt: skip
    # links refused since, proposals still open
    last = duplicates.apply(project, {}, same_share=settings.library.same_share)
    adding.same["unlinked"] = adding.same.get("unlinked", 0) + last["unlinked"]
    adding.same["pending"] = last["pending"]
    library = load_library(project)
    unread += len(adding.unread)
    outcomes = list(adding.outcomes.values())
    code = _report_add(project, settings, library, outcomes, adding.probes, unread, missing)
    return _report_same(adding, asks_descriptions(project, settings)) or code


def _report_same(adding: _Adding, asked: bool) -> int:
    """What the fingerprints found, in numbers and ids; 1 when a fingerprint failed. The
    relations proposed wait for the owner's word only where the owner is ``asked`` for the
    sheets."""
    for track_id, error_code in sorted(adding.unprinted.items()):
        print(f"{track_id}: not fingerprinted ({error_code}); the next add tries again")
    same = adding.same
    if any(same.get(k) for k in ("linked", "unlinked")):
        print(f"same recordings: {same.get('linked', 0)} same_as link(s) made, "
              f"{same.get('unlinked', 0)} removed (distinct_from)")  # fmt: skip
    if same.get("pending") and asked:
        print(f"{same['pending']} relation(s) proposed, waiting for your word "
              f"({same.get('proposed', 0)} new): build/music/similar.json")  # fmt: skip
    return 1 if adding.unprinted else 0


def _report_add(
    project: Project,
    settings: Settings,
    library: Library,
    outcomes: list[Added],
    results: dict[str, Any],
    unread: int,
    missing: list[str],
) -> int:
    known = {t.id for t in library.tracks}
    for outcome in outcomes:
        if outcome.displaced is not None:
            print(f"{outcome.displaced}: its file now holds other content, taken in as "
                  f"{outcome.track}; {outcome.displaced} misses that file")  # fmt: skip
        if outcome.kind == "known" or outcome.track not in known:
            continue
        label = track_label(project, settings, library.get(outcome.track))
        named = "" if label == outcome.track else f" ({label})"
        said = {"new": "new", "joined": "one more file of it", "moved": "found at a new place"}
        print(f"{outcome.track}: {said[outcome.kind]}{named}")
    failed = 0
    for track_id, result in sorted(results.items()):
        if result.ok:
            continue
        failed += 1
        line = f"{track_id}: not probed ({result.error_code})"
        if detail_open(project, settings, track_id) and result.error:
            line += f": {result.error}"
        print(line)
    if unread:
        print(f"{unread} files could not be read")
    changed = sum(o.kind != "known" for o in outcomes)
    probed = sum(r.ok for r in results.values())
    if not changed and not results:
        print("nothing new")
    else:
        print(f"{changed} files taken in, {probed} tracks probed, {failed} not probed")
    return 1 if failed or unread or missing else 0


def _run_status(args: argparse.Namespace) -> int:
    project = _project(args)
    paths.require_music(project)
    if args.volume:
        return _volume_status(project, args.volume)
    tracks = load_library(project).tracks
    probed = [t.seconds for t in tracks if t.seconds is not None]
    decoded = sum(t.decoded is not None for t in tracks)
    print(f"{len(tracks)} tracks: {len(probed)} probed, {decoded} decoded")
    print(f"length of the probed tracks: {_duration(sum(probed))}")
    build = project.root / paths.BUILD_DIR
    used = sum(p.stat().st_size for p in build.rglob("*") if p.is_file()) if build.is_dir() else 0
    print(f"{paths.BUILD_DIR.as_posix()}/: {_size(used)}")
    _print_usage(project, None)
    return 0


def _print_usage(project: Project, volume: str | None) -> None:
    used = budget.usage(project, volume)
    parts = ", ".join(f"{kind} {_size(count)}" for kind, count in used.items())
    print(f"room taken: {_size(sum(used.values()))} ({parts}); "
          f"{_size(budget.free_bytes(project))} free")  # fmt: skip


def _volume_status(project: Project, volume: str) -> int:
    """A volume's plans, mixes, coverage, unused tracks and room: numbers, ids and paths only,
    so that it says nothing of a volume past the reading boundary."""
    from fullcast.music.mixes import is_fresh, read_mix, volume_sources
    from fullcast.music.plans import load_plan, planned_chapters
    from fullcast.music.render import mixes_estimate

    project.volume_settings(volume)  # validates the name
    planned = planned_chapters(project, volume)
    sources = volume_sources(project, volume, planned) if planned else {}
    print(f"{volume}: {len(planned)} plan(s), {len(sources)} with cues")
    counts = {"fresh": 0, "stale": 0, "missing": 0}
    for chapter in sources:
        try:
            info = read_mix(project, volume, chapter)
        except MusicError:
            info = None
        if info is None and not paths.mix_path(project, volume, chapter).exists():
            state = "missing"
        else:
            state = "fresh" if is_fresh(project, volume, chapter) else "stale"
        counts[state] += 1
        line = f"{volume}/{chapter}: mix {state}"
        if info is not None:
            line += f", coverage {info.coverage:.0%}"
        print(line)
    print(f"mixes: {counts['fresh']} fresh, {counts['stale']} stale, {counts['missing']} missing")
    cited = {cue.track for c in sources for cue in load_plan(project, volume, c).cues}
    unused = [t.id for t in load_library(project).tracks if t.id not in cited]
    named = f" ({' '.join(unused)})" if unused else ""
    print(f"tracks not used in {volume}: {len(unused)}{named}")
    _print_usage(project, volume)
    estimate = mixes_estimate(project, volume, list(sources))
    print(f"room the mixes of {volume} take once made: about {_size(estimate)}")
    return 0


def _run_clean(args: argparse.Namespace) -> int:
    project = _project(args)
    paths.require_music(project)
    if args.volume:
        project.volume_settings(args.volume)  # validates the name
    every = not (args.mixes or args.decoded or args.listen)
    found = budget.removable(
        project, args.volume, mixes=every or args.mixes, decoded=every or args.decoded,
        listen=every or args.listen,
    )  # fmt: skip
    for path, size in found:
        print(f"{paths.relative(project, path)}  {_size(size)}")
    total = _size(sum(size for _, size in found))
    if not found:
        print("nothing to remove")
    elif not args.yes:
        print(f"{len(found)} file(s), {total}: nothing removed; add --yes to remove them")
    else:
        import contextlib

        from fullcast.produce_state import VolumeLock

        locked: list[str] = []
        if every or args.mixes:  # a rendering of the volume may be writing its .part
            chapters = project.root / "build" / "chapters"
            relisten = project.root / paths.BUILD_DIR / "relisten"
            for path, _ in found:
                for root, depth in ((chapters, 1), (relisten, 2)):
                    if path.is_relative_to(root) and len(path.relative_to(root).parts) > depth:
                        name = path.relative_to(root).parts[0]
                        if name not in locked:
                            locked.append(name)
            if args.volume and args.volume not in locked:
                locked.append(args.volume)
        with contextlib.ExitStack() as held:
            for volume in locked:
                held.enter_context(VolumeLock(project.root, volume).held(project, print))
            for path, _ in found:
                path.unlink(missing_ok=True)
        print(f"{len(found)} file(s) removed, {total} freed")
    return 0


def _run_check(args: argparse.Namespace) -> int:
    from fullcast.music.check import check_library, check_volume, has_errors

    project = _project(args)
    paths.require_music(project)
    findings = [("", f) for f in check_library(project)]
    if args.volume:
        volumes = [args.volume]
    else:
        plans = paths.music_dir(project) / "plans"
        found = plans.iterdir() if plans.is_dir() else ()
        named = [p.name for p in found if p.is_dir() and volume_number(p.name) is not None]
        volumes = sorted(named, key=lambda name: (volume_number(name), name))
    for volume in volumes:
        findings.extend((volume, f) for f in check_volume(project, volume))
    for volume, finding in findings:
        where = f"{volume}/{finding.chapter}" if finding.chapter else (volume or "music")
        if finding.cue:
            where += f" cue {finding.cue}"
        mark = " (estimated)" if finding.estimated else ""
        print(f"{finding.level} {finding.code} {where}: {finding.text}{mark}")
    errors = sum(f.level == "error" for _, f in findings)
    print(f"{errors} error(s), {len(findings) - errors} warning(s)")
    return 1 if has_errors([f for _, f in findings]) else 0


def _run_render(args: argparse.Namespace) -> int:
    from fullcast.music.render import render_volume
    from fullcast.produce_state import VolumeLock

    project = _project(args)
    paths.require_music(project)
    project.volume_settings(args.volume)  # validates the name
    with VolumeLock(project.root, args.volume).held(project, print):
        report = render_volume(project, args.volume, args.chapters or None,
                               open_session=sessions.default_session(), out=print)  # fmt: skip
    print(f"{len(report.rendered)} chapter(s) mixed, {len(report.kept)} unchanged")
    return 0


def _run_recognize(args: argparse.Namespace) -> int:
    from fullcast.music.recognize import ask_confirmations, recognize, record_confirmations

    project = _project(args)
    if args.confirm:
        record_confirmations(project, out=print)
        made = ask_confirmations(project, sessions.default_session(), args.source, out=print)
        print(f"{len(made)} request(s) made")
        return 0
    counts = recognize(project, sessions.default_session(), args.source, args.media_items or None,
                       tolerant=args.tolerant, full_mix=args.full_mix, out=print)  # fmt: skip
    print(f"{len(counts)} media item(s) searched, {sum(counts.values())} passage(s) found")
    return 0


def _run_analyze(args: argparse.Namespace) -> int:
    from fullcast.music.analysis import analyze_tracks

    if args.instruments and args.no_gpu:
        print("--instruments needs the GPU: run it without --no-gpu")
        return 1
    project = _project(args)
    paths.require_music(project)
    library = load_library(project)
    tracks = [t.id for t in library.tracks] if args.all else list(args.tracks)
    if not tracks:
        print("nothing to analyse: name tracks (t0012) or give --all")
        return 1
    for track in tracks:
        library.get(track)  # refuses an unknown id before anything runs
    if args.variants:
        from fullcast.music.decoding import ensure_decoded

        ensure_decoded(project, sessions.default_session(), tracks, out=print)
    if args.vocals:
        from fullcast.music.vocals import propose

        sung = propose(project, sessions.default_session(), tracks, out=print)
        print(f"{len(sung)} proposal(s) made ({sum(sung.values())} sung), "
              f"{len(set(tracks)) - len(sung)} up to date or not measured")  # fmt: skip
    code = 0
    if args.instruments:
        from fullcast.music.instruments import measure_instruments

        if not measure_instruments(project, sessions.default_session(), tracks, out=print):
            code = 1
    if not (args.vocals or args.instruments or args.variants):
        modes = analyze_tracks(project, sessions.default_session(), tracks, gpu=not args.no_gpu,
                               out=print)  # fmt: skip
        degraded = sum(mode == "degraded" for mode in modes.values())
        print(f"{len(modes)} track(s) analysed ({degraded} degraded), "
              f"{len(set(tracks)) - len(modes)} up to date or not analysed")  # fmt: skip
    hints.measure(project, sessions.default_session(), tracks, out=print)
    if args.variants:  # after the hints, which hold what it finds
        hints.measure_variants(project, sessions.default_session(), tracks, out=print)
    from fullcast.music import moods

    moods.learn(project, sessions.default_session(), out=print)  # after the prints of any pass
    return code


def _seconds(sample: int) -> str:
    from fullcast.music.analysis import RATE

    return f"{sample / RATE:.2f} s"


# a point this close before a downbeat counts in that downbeat's bar (a repeat's exact return
# may fall up to a few hundredths before it)
BAR_TOLERANCE_S = 0.2


def _bar(downbeats: tuple[int, ...], at: int) -> str:
    """``bar N`` of the point ``at``: bar 1 starts at the first downbeat; "" without bars."""
    import bisect

    from fullcast.music.analysis import RATE

    if not downbeats:
        return ""
    number = bisect.bisect_right(downbeats, at + round(BAR_TOLERANCE_S * RATE))
    return f"  bar {number}" if number else "  before bar 1"


def _show_form(project: Project, track: Any) -> list[str]:
    """The form of a track in numbers: nothing in it is a title or a text of the work."""
    from fullcast.music.analysis import (
        TRANSITION_KINDS,
        TRANSITION_NOVELTY,
        is_current,
        load_analysis,
    )

    found = load_analysis(project, track.id)
    if found is None:
        return [f"form: not analysed (fullcast music analyze {track.id})"]
    a = found.analyzer
    state = "" if is_current(found, track) else " (stale: it speaks of another decoding)"
    lines = [f"form: {a.name} {a.version}, mode {a.mode}{state}"]
    if a.mode == "degraded":
        why = {"no_model": "the beats model was not run",
               "no_beats": "the beats model found no pulse"}.get(found.degraded, "")  # fmt: skip
        lines.append(f"  bars measured without the beats model: unreliable"
                     f"{f' ({why})' if why else ''}")  # fmt: skip
    lines.append(f"  bpm {found.bpm:g}, {len(found.beats)} beats, {len(found.downbeats)} "
                 f"downbeats, uniform: {'yes' if found.uniform else 'no'}")  # fmt: skip
    key = found.key_moment
    lines.append(f"  key moment: {_seconds(key['at'])} ({key['reason']})" if key else
                 "  key moment: none")  # fmt: skip
    lines.append(f"  sections ({len(found.sections)}):")
    lines += [f"    {_seconds(x['start'])} - {_seconds(x['end'])}  {x['kind']}, level "
              f"{x['level_db']:g} dB, slope {x['slope_db_10s']:g} dB/10 s, brightness "
              f"{x['brightness']:g}" for x in found.sections]  # fmt: skip
    lines.append(f"  silences ({len(found.silences)}):")
    lines += [f"    {_seconds(a)} - {_seconds(b)}" for a, b in found.silences]
    lines.append(f"  articulations ({len(found.articulations)}; * a transition may start or "
                 f"land there: {' or '.join(TRANSITION_KINDS)}, or novelty "
                 f">= {TRANSITION_NOVELTY:g}):")  # fmt: skip
    for x in found.articulations:
        mark = "*" if x["kind"] in TRANSITION_KINDS or x["novelty"] >= TRANSITION_NOVELTY else " "
        lines.append(f"   {mark}{_seconds(x['at'])}{_bar(found.downbeats, x['at'])}  {x['kind']}, "
                     f"{'confirmed' if x['confirmed'] else 'not confirmed'}, novelty "
                     f"{x['novelty']:.3f}")  # fmt: skip
    lines.append(f"  repeats ({len(found.repeats)}, best first):")
    lines += [f"    {_seconds(x['a'])}{_bar(found.downbeats, x['a'])} <-> {_seconds(x['b'])}"
              f"{_bar(found.downbeats, x['b'])}  {x['bars']} bars, score "
              f"{x['score']:g}, gap {x['gap_db']:g} dB" for x in found.repeats]  # fmt: skip
    if found.segments is None:
        lines.append("  segments: none (analysed without the structure model)")
    else:
        lines.append(f"  segments ({len(found.segments)}, labels of the structure model):")
        lines += [f"    {_seconds(x['start'])}{_bar(found.downbeats, x['start'])} - "
                  f"{_seconds(x['end'])}{_bar(found.downbeats, x['end'])}  "
                  f"{_seconds(x['end'] - x['start'])}  {x['label']}"
                  for x in found.segments]  # fmt: skip
    return lines


def _sung_line(sung: dict) -> str:
    """The sung hint in words; a voice with next to no words may be a choir or an instrument."""
    words = sung["words"]
    if sung["probable"]:
        said = "probably sung"
    elif sung["probable"] is None:
        said = "a voice, words not counted"
    else:
        said = "not sung" if words is None else "a voice but few words (a choir?)"
    said += f"; voice {sung['voice_share']:.0%}"
    if words is not None:
        said += f", {words} words"
    if sung["language"]:
        said += f", language {sung['language']}"
    return f"  sung: {said}"


def _show_instruments(project: Project, track: str) -> list[str]:
    """What the AudioSet model hears, and the tracks that sound close."""
    from fullcast.music.instruments import load_prints, neighbours

    found = load_prints(project, track)
    if found is None:
        return ["  instruments and close tracks: not measured (fullcast music analyze "
                f"{track} --instruments)"]  # fmt: skip
    # "; " between instruments: a class name of AudioSet may hold a comma
    heard = "; ".join(f"{name} {p:.0%}" for name, p in found["instruments"])
    close = ", ".join(f"{n['track']} ({n['cosine']:.2f})" for n in neighbours(project, track))
    return [f"  instruments: {heard or 'none heard'}", f"  sounds close to: {close or 'none'}"]


def _transposed(semitones: int) -> str:
    if semitones == 0:
        return "same key"
    steps = f"{abs(semitones)} semitone" + ("" if abs(semitones) == 1 else "s")
    return f"{steps} {'higher' if semitones > 0 else 'lower'}"


SHOWN_PAIRS = 5


def _listed(found: list, measure: str, say: Any) -> str:
    """The first ``SHOWN_PAIRS`` pairs of ``found`` (best first), then how many others there are,
    from which measure, and how many of them are to ask."""
    if not found:
        return "none"
    said = ", ".join(say(entry) for entry in found[:SHOWN_PAIRS])
    others = found[SHOWN_PAIRS:]
    if others:
        said += f", and {len(others)} more from {others[-1][measure]:.2f}"
        asked = sum(entry["ask"] for entry in others)
        said += f" ({asked} to ask)" if asked else ""
    return said


def _show_variants(project: Project, track: str, found: dict | None) -> str:
    """The tracks holding the melody, and where the longest common passage starts."""
    if found is None or found.get("variants") is None:
        return f"  same melody: not measured (fullcast music analyze {track} --variants)"

    def say(v: dict) -> str:
        return (
            f"{v['track']} ({v['score']:.2f}, {_transposed(v['transposition'])}, "
            f"at {v['at_s']:g} s here and {v['other_at_s']:g} s there"
            f"{', to ask' if v['ask'] else ''})"
        )

    return f"  same melody: {_listed(hints.variants(project, track), 'score', say)}"


def _show_mood(project: Project, track: Any) -> list[str]:
    """The mood learned from the source's usages; nothing without it."""
    from fullcast.music import moods

    found = moods.load_moods(project)
    entry = None if found is None else found["tracks"].get(track.id)
    if entry is None:
        return []
    length = track.decoded.samples / placing.RATE
    heard = ", ".join(f"{group} {a:g}-{b:g} s" for group, a, b in moods.spans(entry, length))
    count = found["passages"]
    said = f"{count} passage" + ("" if count == 1 else "s")
    return [f"  mood: {heard} (learned from {said} of the source)"]


def _show_hints(project: Project, track: Any, sheet: Any) -> list[str]:
    """What the tool measures of a track, leads to hear: ids and numbers only. Once the sheet
    says ``vocals``, the owner's word stands and the sung line is left out; the passages without
    singing stay (bookends need them)."""
    from fullcast.music.vocals import load_proposal

    found = hints.load_hints(project, track.id)
    lines = ["computed hints, to be heard:"]
    if found is None:
        lines.append(f"  none computed (fullcast music analyze {track.id})")
    else:
        energy = found["energy"]
        loud = "silence" if energy["lufs"] is None else f"{energy['lufs']:g} LUFS"
        lines.append(f"  energy: {loud}, {energy['attacks_per_s']:g} attacks per second")
    # from the proposal itself, not the hints file: it shows for a track without hints too
    pcm = track.decoded.pcm_sha256 if track.decoded else None
    sung = None if pcm is None else hints.sung_hint(project, track.id, pcm)
    if sung is not None:
        if sheet.vocals == "unknown" or sheet.described_by == "ai":
            lines.append(_sung_line(sung))
        spans = load_proposal(project, track.id)["vocal_free"]
        free = ", ".join(f"{a:g}-{b:g} s" for a, b in spans) or "none"
        lines.append(f"  without singing: {free}")
    if found is not None:
        if found["twins"] is None:
            lines.append("  twins: not known (no chroma yet)")
        else:
            close = _listed(hints.twins(project, track.id), "correlation",
                            lambda t: f"{t['track']} ({t['correlation']:.2f})")  # fmt: skip
            lines.append(f"  twins: {close}")
    lines.append(_show_variants(project, track.id, found))
    lines += _show_instruments(project, track.id)
    return lines + _show_mood(project, track)


def _run_show(args: argparse.Namespace) -> int:
    from fullcast.music.sheets import load_sheet
    from fullcast.spoilers import write_private

    project = _project(args)
    paths.require_music(project)
    settings = load_settings(project)
    track = load_library(project).get(args.track)
    sheet = load_sheet(project, track.id)
    lines = [f"{track.id}"]
    length = f"{_duration(track.seconds)}" if track.seconds is not None else "not probed"
    lines.append(f"  length {length}, codec {track.codec or '?'}, {len(track.files)} file(s)")
    if track.decoded is not None:
        d = track.decoded
        lines.append(f"  decoded: {d.samples} samples at {d.rate} Hz, pcm_sha256 "
                     f"{d.pcm_sha256[:12]}")  # fmt: skip
    else:
        lines.append("  decoded: no")
    if track.same_as:
        lines.append(f"  same recording as {track.same_as}")
    lines.append(f"sheet: vocals {sheet.vocals}, energy {sheet.energy or '-'}, forward only: "
                 f"{'yes' if sheet.forward_only else 'no'}, {len(sheet.forbidden_arrivals)} "
                 f"forbidden arrival(s), {len(sheet.grid)} grid span(s)"
                 f"{', described by the AI' if sheet.described_by == 'ai' else ''}")  # fmt: skip
    detail = {
        "title": track.title or "", "album": track.album or "", "name": track.name,
        "folder": track.folder, "files": [f.path for f in track.files],
        "description": sheet.description, "mood": list(sheet.mood),
        "use_for": list(sheet.use_for), "avoid_for": list(sheet.avoid_for),
        "theme_of": list(sheet.theme_of), "reserved_for": sheet.reserved_for,
        "notes": sheet.notes,
    }  # fmt: skip
    if detail_open(project, settings, track.id):
        lines.append("detail:")
        for key, value in detail.items():
            if value:
                shown = ", ".join(value) if isinstance(value, list) else value
                lines.append(f"  {key}: {shown}")
    else:
        where = write_private(project, None, {"music_track": track.id, **detail})
        lines.append(f"detail (title, files, sheet text): {where}")
    lines += _show_form(project, track)
    lines += _show_hints(project, track, sheet)
    lines += _show_transitions(project, track.id)
    print("\n".join(lines))
    return 0


# -- the transitions register: propose, reopen, and the list of show ---------------------------

# Defaults of a proposal by hand, from the owner's practice and in the curves he heard
# (skills/reference/music.md, "Fade shapes of a change"): loops and jumps 5 ms sqrt, an entry 30 ms
# ramp, a stop cut on its silence, a crossing 1 s sqrt.
PROPOSE_FADE_MS = {"loop": 5.0, "jump": 5.0, "entry": 30.0, "stop": 0.0, "cross": 1000.0}
PROPOSE_SHAPE = {"loop": "sqrt", "jump": "sqrt", "entry": "ramp", "stop": "linear",
                 "cross": "sqrt"}  # fmt: skip


def _show_transitions(project: Project, track_id: str) -> list[str]:
    """The transitions of a track: ids, kinds, instants, states; nothing of the work."""
    from fullcast.music.registry import load_registry

    try:
        registry = load_registry(project)
    except MusicError as refused:
        return [f"transitions: the register cannot be read ({refused})"]
    mine = [e for e in registry.entries if track_id in (e.track, e.to_track)]
    lines = [f"transitions ({len(mine)}):"]
    for e in mine:
        where = " -> ".join(_seconds(p) for p in (e.from_, e.to) if p is not None)
        other = f" to {e.to_track}" if e.to_track else ""
        cited = f", hears {e.supersedes} again" if e.supersedes else ""
        lines.append(f"  {e.id}  {e.kind}{other}  {where}  fade {e.fade.samples} "
                     f"{e.fade.shape}  {e.state}{cited}")  # fmt: skip
    return lines


def _samples(seconds: float | None, rate: int) -> int | None:
    return None if seconds is None else round(seconds * rate)


def _run_propose(args: argparse.Namespace) -> int:
    from fullcast.music.registry import Candidate, Fade, add_proposed, facts

    project = _project(args)
    paths.require_music(project)
    library = load_library(project)
    for track_id in (args.track, args.to_track):
        if track_id is None:
            continue
        if library.get(track_id).decoded is None:
            raise MusicError(f"track {track_id} is not decoded; run fullcast music analyze "
                             f"{track_id} first")  # fmt: skip
    rate = library.get(args.track).decoded.rate
    fade_ms = PROPOSE_FADE_MS[args.kind] if args.fade_ms is None else args.fade_ms
    candidate = Candidate(
        kind=args.kind, track=args.track, to_track=args.to_track,
        from_=_samples(args.from_s, rate), to=_samples(args.to_s, rate),
        fade=Fade(round(fade_ms * rate / 1000), args.shape or PROPOSE_SHAPE[args.kind]),
        to_ending=args.to_ending,
    )  # fmt: skip
    candidate = facts(project, library, candidate)
    made = add_proposed(project, [candidate], origin="manual")
    if not made:
        print("left out: a transition at these points (within 20 ms) and in this class of fade "
              "is already in the register")  # fmt: skip
        return 1
    bars = "" if candidate.bars is None else f", {candidate.bars} bar(s)"
    on = "yes" if candidate.on_articulation else "no"
    print(f"{made[0]}: {args.kind} proposed (grid {candidate.grid}{bars}, on an articulation: "
          f"{on}); it is heard as the others are")  # fmt: skip
    return 0


def _run_reopen(args: argparse.Namespace) -> int:
    from fullcast.music.registry import reopen

    project = _project(args)
    made = reopen(project, args.transition)
    print(f"{made}: {args.transition} proposed again, to be heard; {args.transition} stays as "
          "it is until then")  # fmt: skip
    return 0


def _run_candidates(args: argparse.Namespace) -> int:
    from fullcast.music.candidates import propose_for, propose_from_sources

    project = _project(args)
    said: set[str] = set()  # tracks without an analysis, named once
    added = propose_for(project, sessions.default_session(), args.tracks, again=args.again,
                        out=print, said=said)  # fmt: skip
    from_sources = propose_from_sources(project, sessions.default_session(), args.tracks,
                                        out=print, said=said)  # fmt: skip
    for track, count in from_sources.items():
        added[track] = added.get(track, 0) + count
    for track, count in added.items():
        print(f"{track}: {count} candidate(s) added")
    print(f"{len(added)} track(s) passed, {sum(added.values())} candidate(s) added; they are "
          "heard as the others are")  # fmt: skip
    return 0


def register(subparsers: Any) -> None:
    """Register ``fullcast music`` and its steps."""
    parser = subparsers.add_parser("music", help="music under the narration (docs/music.md)")
    steps = parser.add_subparsers(dest="step", metavar="<step>", required=True)
    init = steps.add_parser("init", help="make music/ and its settings, music/music.toml")
    where = init.add_mutually_exclusive_group()
    where.add_argument("--project", help="project folder (default: search upwards from here)")
    where.add_argument("--alone", nargs="?", const=".", metavar="FOLDER",
                       help="a folder that holds music only, without a book "
                       "(default: the current folder)")  # fmt: skip
    init.set_defaults(handler=_run_init)
    add = steps.add_parser("add", help="take tracks into music/library.json by their content")
    add.add_argument(
        "paths",
        nargs="*",
        help="folders or files of tracks (default: the [[tracks]] of music.toml)",
    )
    add.set_defaults(handler=_run_add)
    status = steps.add_parser("status", help="the catalogue in numbers; with a volume, its mixes")
    status.add_argument("volume", nargs="?", help="a volume, e.g. vol03: its plans and mixes")
    status.set_defaults(handler=_run_status)
    check = steps.add_parser("check", help="check the catalogue and the plans of the chapters")
    check.add_argument("--volume", help="only the plans of this volume, e.g. vol03")
    check.set_defaults(handler=_run_check)
    render = steps.add_parser("render", help="mix the chapters of a volume that have a plan")
    render.add_argument("volume", help="the volume, e.g. vol03")
    render.add_argument("chapters", nargs="*", help="only these chapters, e.g. 07 08")
    render.set_defaults(handler=_run_render)
    recognize = steps.add_parser(
        "recognize", help="find the tracks heard in a source's media items"
    )
    recognize.add_argument("source", help="the media source, as named in media/media.toml")
    recognize.add_argument("media_items", nargs="*", help="only these media items, e.g. e01 e02")
    recognize.add_argument("--tolerant", action="store_true",
                           help="the tolerant pass: hints to confirm by ear")  # fmt: skip
    recognize.add_argument("--full-mix", action="store_true",
                           help="with --tolerant: on the media items' whole track")  # fmt: skip
    recognize.add_argument("--confirm", action="store_true",
                           help="file the answers, ask to hear tolerant passages")  # fmt: skip
    recognize.set_defaults(handler=_run_recognize)
    clean = steps.add_parser("clean", help="say, then remove with --yes, what can be made again")
    clean.add_argument("volume", nargs="?", help="only the mixes and extracts of this volume")
    clean.add_argument("--mixes", action="store_true", help="the mixes and extracts")
    clean.add_argument("--decoded", action="store_true", help="decodings no plan cites")
    clean.add_argument("--listen", action="store_true", help="listening sounds already copied")
    clean.add_argument("--yes", action="store_true", help="remove them (else: list only)")
    clean.set_defaults(handler=_run_clean)
    analyze = steps.add_parser("analyze", help="the form of tracks: beats, sections, repeats")
    analyze.add_argument("tracks", nargs="*", help="track ids, e.g. t0012")
    analyze.add_argument("--all", action="store_true", help="every track of the catalogue")
    analyze.add_argument("--no-gpu", action="store_true",
                         help="without the beats model (degraded bars)")  # fmt: skip
    analyze.add_argument("--vocals", action="store_true",
                         help="propose sung or not, from the voice separated (GPU)")  # fmt: skip
    analyze.add_argument("--instruments", action="store_true",
                         help="instruments heard and close tracks (large model, GPU)")  # fmt: skip
    analyze.add_argument("--variants", action="store_true",
                         help="the same melody in other tracks (no GPU)")  # fmt: skip
    analyze.set_defaults(handler=_run_analyze)
    show = steps.add_parser("show", help="one track: catalogue, sheet and form")
    show.add_argument("track", help="a track id, e.g. t0012")
    show.set_defaults(handler=_run_show)
    from fullcast.music.registry import KINDS, SHAPES

    propose = steps.add_parser("propose", help="a transition given by its points, to be heard")
    propose.add_argument("--kind", required=True, choices=KINDS, help="the kind of transition")
    propose.add_argument("--track", required=True, help="the track, e.g. t0012")
    propose.add_argument("--to-track", help="the track taken up by a cross")
    propose.add_argument("--from", dest="from_s", type=float, metavar="SECONDS",
                         help="played up to here (excluded); not for an entry")  # fmt: skip
    propose.add_argument("--to", dest="to_s", type=float, metavar="SECONDS",
                         help="taken up here, the pre-roll included; not for a stop")  # fmt: skip
    propose.add_argument("--fade-ms", type=float, metavar="MS",
                         help="the fade, in milliseconds (0: a cut; default by kind)")  # fmt: skip
    propose.add_argument("--shape", choices=SHAPES, help="the fade's shape (default by kind)")
    propose.add_argument("--to-ending", action="store_true",
                         help="a jump to the real end of the track")  # fmt: skip
    propose.set_defaults(handler=_run_propose)
    reopen = steps.add_parser("reopen", help="hear a decided transition again")
    reopen.add_argument("transition", help="a transition id, e.g. x00041")
    reopen.set_defaults(handler=_run_reopen)
    for step in (add, status, check, render, recognize, clean, analyze, show, propose,
                 reopen):  # fmt: skip
        step.add_argument("--project", help="project folder (default: search upwards from here)")
    candidates = steps.add_parser("candidates", help="propose the transitions a track's form gives")
    candidates.add_argument("tracks", nargs="+", help="track ids, e.g. t0012")
    candidates.add_argument("--again", action="store_true",
                            help="pass tracks unchanged since their last pass again")  # fmt: skip
    candidates.add_argument("--project", help="project folder (default: search upwards from here)")
    candidates.set_defaults(handler=_run_candidates)
    check.add_argument("--sounds", action="store_true",
                       help="also check every kept transition against its sound heard")  # fmt: skip
    check.set_defaults(handler=_run_check_sounds)
    extract = steps.add_parser("extract", help="a passage of a track, as a file the page plays")
    extract.add_argument("track", help="a track id, e.g. t0012")
    extract.add_argument("--from", dest="from_s", type=float, required=True, metavar="SECONDS",
                         help="where the passage starts, in seconds of the track")  # fmt: skip
    extract.add_argument("--to", dest="to_s", type=float, required=True, metavar="SECONDS",
                         help="where it ends (excluded)")  # fmt: skip
    extract.add_argument("--project", help="project folder (default: search upwards from here)")
    extract.set_defaults(handler=_run_extract)
    ask = steps.add_parser("ask", help="make the listening sounds and the transition requests")
    ask.add_argument("tracks", nargs="*", help="only the transitions of these tracks, e.g. t0012")
    ask.add_argument("--volume", help="the volume the transitions are heard for, e.g. vol03")
    ask.add_argument("--project", help="project folder (default: search upwards from here)")
    ask.set_defaults(handler=_run_ask)
    record = steps.add_parser("record", help="file the answers of transition requests")
    record.add_argument("request", nargs="?", help="only this request (default: every answered)")
    record.add_argument("--project", help="project folder (default: search upwards from here)")
    record.set_defaults(handler=_run_record)
    brief = steps.add_parser("brief", help="the chapter dossiers and the digest of the sheets")
    brief.add_argument("volume", help="the volume, e.g. vol03")
    brief.add_argument("chapters", nargs="*", help="only these chapters, e.g. 07 08")
    brief.add_argument("--project", help="project folder (default: search upwards from here)")
    brief.set_defaults(handler=_run_brief)
    pin = steps.add_parser("pin", help="pin the owner's choice of a track for a segment")
    pin.add_argument("--volume", required=True, help="the volume, e.g. vol03")
    pin.add_argument("--chapter", required=True, help="the chapter, e.g. 07")
    pin.add_argument("--segment", required=True, help="the segment id, e.g. 0042")
    pin.add_argument("--track", required=True, help="the track id, e.g. t0012")
    pin.add_argument("--note", default="", help="why, in your words (never printed)")
    pin.add_argument("--project", help="project folder (default: search upwards from here)")
    pin.set_defaults(handler=_run_pin)
    imported = steps.add_parser("import", help="transitions decided elsewhere, from a table")
    imported.add_argument("table", help="the tab-separated table (skills/reference/music.md)")
    imported.add_argument("--dry-run", action="store_true",
                          help="say what would be done; write and copy nothing")  # fmt: skip
    imported.add_argument("--project", help="project folder (default: search upwards from here)")
    imported.set_defaults(handler=_run_import)
    bookends = steps.add_parser("bookends", help="write a volume's bookend chapters and "
                                "their plan from music/bookends.toml")  # fmt: skip
    bookends.add_argument("volume", help="the volume, e.g. vol03")
    bookends.add_argument("--force", action="store_true",
                          help="write over the retouched bookends the command refuses (those it "
                          "keeps stay; delete a chapter's text and annotation to have it "
                          "written again)")  # fmt: skip
    bookends.add_argument("--project", help="project folder (default: search upwards from here)")
    bookends.set_defaults(handler=_run_bookends)


# -- the planner's brief, and the owner's pins -------------------------------------------------


def _run_brief(args: argparse.Namespace) -> int:
    from fullcast.music import media_source
    from fullcast.music.brief import write_brief
    from fullcast.music.scenes import link
    from fullcast.spoilers import public_path

    project = _project(args)
    linked = link(project, args.volume, out=print) if media_source.available(project) else None
    report = write_brief(project, args.volume, args.chapters or None)
    print(f"{public_path(project, report.folder)}: {len(report.chapters)} chapter dossier(s), "
          f"{report.tracks} track(s) in the digest, {len(report.batches)} batch(es)")  # fmt: skip
    if linked is not None:
        print(f"{linked} scene(s) of a source linked to {args.volume} (proposals)")
    return 0


def _run_pin(args: argparse.Namespace) -> int:
    from fullcast.music.pins import add_pin

    project = _project(args)
    pin = add_pin(project, args.volume, args.chapter, args.segment, args.track, args.note)
    print(f"{pin.id}: {pin.track} pinned on segment {pin.segment} of {pin.volume} "
          f"{pin.chapter} (music/pins.json)")  # fmt: skip
    return 0


# -- the sounds: extract, and the check by sound ------------------------------------------------


def _run_check_sounds(args: argparse.Namespace) -> int:
    """``check``, then with ``--sounds`` every kept transition against its sound heard, in
    numbers and ids."""
    _record_first(_project(args))
    code = _run_check(args)
    if not args.sounds:
        return code
    from fullcast.music.decoding import ensure_decoded
    from fullcast.music.proofs import verify
    from fullcast.music.registry import load_registry

    project = _project(args)
    kept = [e for e in load_registry(project).entries if e.state == "kept"]
    heard = [e for e in kept if e.listen is not None]
    if not heard:
        print(f"sounds: no kept transition with its sound heard ({len(kept)} kept)")
        return code
    tracks = [t for e in heard for t in (e.track, e.to_track) if t is not None]
    ensure_decoded(project, sessions.default_session(), tracks, out=print)
    with sessions.default_session()(project, sessions.NO_VOLUME) as session:
        verdicts = verify(project, session, [e.id for e in heard], out=print)
    passed = sum(how in ("same", "rounding", "tolerance") for how in verdicts.values())
    tolerance = sum(how == "tolerance" for how in verdicts.values())
    failed = sum(how == "failed" for how in verdicts.values())
    other = len(verdicts) - passed - failed
    print(f"sounds: {passed} transition(s) verified ({tolerance} by tolerance), {failed} to "
          f"hear again, {other} not checked, {len(kept) - len(heard)} kept without a sound "
          "heard")  # fmt: skip
    return 1 if failed or other else code


def _run_extract(args: argparse.Namespace) -> int:
    import json

    from fullcast.music.decoding import ensure_decoded
    from fullcast.worker.protocol import MusicSpliceItem

    project = _project(args)
    paths.require_music(project)
    track = load_library(project).get(args.track)  # refuses an unknown id before anything runs
    found = ensure_decoded(project, sessions.default_session(), [track.id], out=print)
    if track.id not in found:
        return 1
    decoded = found[track.id]
    start, stop = round(args.from_s * decoded.rate), round(args.to_s * decoded.rate)
    if not 0 <= start < stop <= decoded.samples:
        raise MusicError(f"the passage {args.from_s:g} s to {args.to_s:g} s is outside "
                         f"{track.id} (0 s to {decoded.samples / decoded.rate:.2f} s)")  # fmt: skip
    decoding = paths.relative(project, paths.decoded_path(project, track.id))
    entry = {"decoded": decoding, "pcm_sha256": decoded.pcm_sha256}
    spec = {"mode": "extract", "track": track.id, "from": start, "to": stop,
            "tracks": {track.id: entry}}  # fmt: skip
    output = paths.listen_dir(project) / f"{track.id}-{start}-{stop}.flac"
    item = MusicSpliceItem(track.id, json.dumps(spec), str(output))
    with sessions.default_session()(project, sessions.NO_VOLUME) as session:
        (result,) = list(session.music_splice([item]))
    if not result.ok:
        line = f"{track.id}: not extracted ({result.error_code})"
        if detail_open(project, load_settings(project), track.id) and result.error:
            line += f": {result.error}"
        print(line)
        return 1
    print(paths.relative(project, output))
    return 0


# -- hearing transitions: ask and record ----------------------------------------------------------


def _record_first(project: Project) -> None:
    """File the answers already submitted, so that none waits behind a check."""
    from fullcast.music.asking import record

    if paths.has_music(project):
        record(project, out=print)


def _run_ask(args: argparse.Namespace) -> int:
    from fullcast.music.asking import ask, record

    project = _project(args)
    paths.require_music(project)
    if args.volume is not None:
        project.volume_settings(args.volume)  # validates the name
    record(project, out=print)  # a point skipped in a submitted answer is asked again
    if not args.tracks and not load_settings(project).plans.transitions:
        print("nothing to ask: the plans of this work take no transitions ([plans] transitions "
              "in music/music.toml); name tracks to hear theirs")  # fmt: skip
        return 0
    made = ask(project, sessions.default_session(), args.tracks or None, volume=args.volume,
               out=print)  # fmt: skip
    print(f"{len(made)} request(s) made: answer them in the Requests tab, then: fullcast music "
          "record")  # fmt: skip
    return 0


def _run_record(args: argparse.Namespace) -> int:
    from fullcast.music.asking import record

    project = _project(args)
    paths.require_music(project)
    done = record(project, args.request, out=print)
    print(f"{done.kept} kept, {done.refused} refused, {done.skipped} skipped")
    return 0


# -- transitions decided elsewhere ---------------------------------------------------------------


def _run_import(args: argparse.Namespace) -> int:
    from fullcast.music.importing import import_table, report

    project = _project(args)
    done = import_table(project, Path(args.table).resolve(), sessions.default_session(),
                        dry_run=args.dry_run)  # fmt: skip
    if args.dry_run:
        print("dry run: nothing written, nothing copied")
    report(done, print)
    return 0


# -- bookends -------------------------------------------------------------------------------------


def _run_bookends(args: argparse.Namespace) -> int:
    """Write the volume's bookend chapters, then its bookends plan; numbers and paths only on
    the screen."""
    from fullcast.music.bookends import bookend_chapters, write_chapters, write_plan

    project = _project(args)
    paths.require_music(project)
    project.volume_settings(args.volume)  # validates the name
    if not paths.bookends_path(project).is_file():
        print(f"{paths.relative(project, paths.bookends_path(project))}: not found; nothing "
              "to write")  # fmt: skip
        return 0
    chapters = bookend_chapters(project, args.volume)
    if not chapters:
        print(f"no part for {args.volume} in music/bookends.toml: nothing to write")
        return 0
    written, kept = write_chapters(project, args.volume, force=args.force)
    written.append(write_plan(project, args.volume))  # after the chapters: a refusal writes neither
    for path in written:
        print(paths.relative(project, path))
    for path in kept:
        print(f"{paths.relative(project, path)}: retouched by hand, kept as it is")
    shown = ", ".join(f"{number} ({kind})" for number, kind in chapters.items())
    print(f"{args.volume}: bookend chapter(s) {shown} {'in place' if kept else 'written'}; "
          "fullcast check, then fullcast "
          "produce, read them like the other chapters")  # fmt: skip
    return 0
