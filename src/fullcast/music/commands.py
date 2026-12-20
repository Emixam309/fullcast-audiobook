"""``fullcast music``: the music of a work (docs/music.md).

``init`` makes ``music/`` with its settings (``music/music.toml``) and a ``.gitignore`` that
leaves the lock out. It never rewrites a settings file that exists, and writes nothing in
``project.toml``.

``add`` takes tracks into the catalogue (``music/library.json``) by their content, then probes
the new ones in the worker (``music_probe``), through passing copies where the container cannot
mount them (``staging``). ``status`` gives the catalogue in numbers. Past the reading boundary,
neither prints a title, a file name nor a path unless the owner allowed that track's title
(``labels``); a worker's error text, which may hold a path, is then left out too.

``check`` reads the catalogue and checks the plans of the chapters (``fullcast.music.check``):
one line per finding, a total, exit code 1 when there is an error.

``render`` mixes the chapters of a volume that have a plan (``fullcast.music.render``), under
the volume lock of ``produce``: it is refused while a ``produce`` of the volume runs.

``recognize`` finds the tracks heard in the episodes of a media source
(``fullcast.music.recognize``): one line of numbers per episode.
"""

from __future__ import annotations

import argparse
import dataclasses
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from fullcast.music import paths, sessions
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
from fullcast.music.settings import DEFAULT_SETTINGS, Settings, load_settings
from fullcast.music.staging import copied_sha256, each_batch, mode_of, sha256_of
from fullcast.project import Project
from fullcast.spoilers import atomic_write_text, volume_number

GITIGNORE = ".lock\n"


def _project(args: argparse.Namespace) -> Project:
    return Project.load(args.project) if args.project else Project.find()


def _run_init(args: argparse.Namespace) -> int:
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


def _size(count: float) -> str:
    for unit, scale in (("GB", 1e9), ("MB", 1e6)):
        if count >= scale:
            return f"{count / scale:.1f} {unit}"
    return f"{count / 1e3:.1f} kB"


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
    trusted: dict[Path, str] = field(default_factory=dict)  # known path and size: its sha256
    outcomes: dict[Path, Added] = field(default_factory=dict)
    probes: dict[str, Any] = field(default_factory=dict)  # by track id
    unread: set[Path] = field(default_factory=set)

    def work(self, session: Any, chosen: dict[Path, Path]) -> dict[Path, Any]:
        from fullcast.session import ItemResult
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
            return results
        items = [MusicProbeItem(tid, str(chosen[o])) for tid, o in targets.items()]
        done = {}
        for result in session.music_probe(items):
            results[targets[result.item]] = result
            done[result.item] = result
        self.probes.update(done)
        if any(r.ok for r in done.values()):
            update_library(self.project, lambda library: _with_probes(library, done))
        return results


def _run_add(args: argparse.Namespace) -> int:
    project = _project(args)
    settings = load_settings(project)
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
    unprobed = {t.files[0].path for t in library.tracks if t.seconds is None}
    adding = _Adding(project, {})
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
        elif file.as_posix() in unprobed:  # known and unchanged, never probed: probe only
            adding.sizes[file] = size
            adding.trusted[file] = sha
    left = len(files) - unread - len(adding.sizes)
    weight = _size(sum(adding.sizes.values()))
    print(f"{len(files)} files found: {len(adding.sizes)} to read ({weight}), "
          f"{left} known and unchanged left unread")  # fmt: skip
    if adding.sizes:
        each_batch(project, list(adding.sizes), mode_of(settings),
                   sessions.default_session(), adding.work)  # fmt: skip
        library = load_library(project)
    unread += len(adding.unread)
    outcomes = list(adding.outcomes.values())
    return _report_add(project, settings, library, outcomes, adding.probes, unread, missing)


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
    tracks = load_library(project).tracks
    probed = [t.seconds for t in tracks if t.seconds is not None]
    decoded = sum(t.decoded is not None for t in tracks)
    print(f"{len(tracks)} tracks: {len(probed)} probed, {decoded} decoded")
    print(f"length of the probed tracks: {_duration(sum(probed))}")
    build = project.root / paths.BUILD_DIR
    used = sum(p.stat().st_size for p in build.rglob("*") if p.is_file()) if build.is_dir() else 0
    print(f"{paths.BUILD_DIR.as_posix()}/: {_size(used)}")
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
    from fullcast.music.recognize import recognize

    project = _project(args)
    counts = recognize(project, sessions.default_session(), args.source, args.episodes or None,
                       out=print)  # fmt: skip
    print(f"{len(counts)} episode(s) searched, {sum(counts.values())} passage(s) found")
    return 0


def register(subparsers: Any) -> None:
    """Register ``fullcast music`` and its steps."""
    parser = subparsers.add_parser("music", help="music under the narration (docs/music.md)")
    steps = parser.add_subparsers(dest="step", metavar="<step>", required=True)
    init = steps.add_parser("init", help="make music/ and its settings, music/music.toml")
    init.set_defaults(handler=_run_init)
    add = steps.add_parser("add", help="take tracks into music/library.json by their content")
    add.add_argument(
        "paths",
        nargs="*",
        help="folders or files of tracks (default: the [[tracks]] of music.toml)",
    )
    add.set_defaults(handler=_run_add)
    status = steps.add_parser("status", help="the catalogue of tracks in numbers")
    status.set_defaults(handler=_run_status)
    check = steps.add_parser("check", help="check the catalogue and the plans of the chapters")
    check.add_argument("--volume", help="only the plans of this volume, e.g. vol03")
    check.set_defaults(handler=_run_check)
    render = steps.add_parser("render", help="mix the chapters of a volume that have a plan")
    render.add_argument("volume", help="the volume, e.g. vol03")
    render.add_argument("chapters", nargs="*", help="only these chapters, e.g. 07 08")
    render.set_defaults(handler=_run_render)
    recognize = steps.add_parser("recognize", help="find the tracks heard in a source's episodes")
    recognize.add_argument("source", help="the media source, as named in media/media.toml")
    recognize.add_argument("episodes", nargs="*", help="only these episodes, e.g. e01 e02")
    recognize.set_defaults(handler=_run_recognize)
    for step in (init, add, status, check, render, recognize):
        step.add_argument("--project", help="project folder (default: search upwards from here)")
