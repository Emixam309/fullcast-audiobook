"""``fullcast media add``, ``media tracks``, ``media assign``, ``media prepare``, ``media
status`` and ``media clean``: declare a source of dubbed episodes, see the tracks its selectors
choose, tie its episodes to volumes, prepare them (``fullcast.media.prepare``), see where they
stand, and free the room of their heavy tracks.

An episode is shown by its source and its code; its file name only when it is readable
(docs/media.md, "The reading boundary"). A message of the system or of the worker about an
episode goes to its ``errors.log`` under ``build/private/`` (``fullcast.media.guard``).
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import re
import sys
import time
from pathlib import Path
from typing import Any

from fullcast.casting import prepare
from fullcast.media import access, files, guard, paths, state, tracks
from fullcast.media import prepare as media_prepare
from fullcast.media.boundary import is_readable
from fullcast.media.config import (
    ACCESS,
    STORIES,
    Episode,
    EpisodeRef,
    MediaConfig,
    Selector,
    Source,
    SubtitleTrack,
    config_path,
    load_config,
    save_config,
)
from fullcast.media.errors import MediaError
from fullcast.project import Project
from fullcast.session import WorkerError
from fullcast.spoilers import Label
from fullcast.worker.protocol import MediaProbe

PATTERN_NOTE = (
    "note: the pattern is written in media/media.toml, which never names an episode's file: "
    "never put an episode's title in it"
)
STRADDLE_RULE = (
    "rule: an episode that covers the end of one volume and the start of the next is tied to "
    "the last volume it covers; tied to the earlier one, it would reveal the start of the next"
)
MOVE_ADVICE = (
    "to avoid the copies, move the episodes to a local drive and set the source's folder "
    "to their new place in media/media.toml"
)
MOUNT_ADVICE = (
    'if the container should read this folder after all, write access = "mount" in the '
    "source in media/media.toml"
)
_VOLUME = re.compile(r"vol\d+")
_GB = 10**9
_MB = 10**6


def _project(args: argparse.Namespace) -> Project:
    return Project.load(args.project) if args.project else Project.find()


def _reconcile(project: Project) -> None:
    """Move what became readable out of the hidden store, and what became hidden into it;
    the screen gets counts and identifiers only."""
    from fullcast.scout import store  # the scout reads the media work: imported when used

    for line in store.report(store.reconcile(project)):
        print(line)


def _identifier(value: str, what: str) -> str:
    try:
        EpisodeRef(value, "e01")
    except MediaError:
        raise MediaError(
            f"a {what} name is made of lowercase letters, digits and dashes, 24 at most",
            {what: value},
            code="ref",
        ) from None
    return value


def _episode_list(source: Source, text: str | None) -> list[str]:
    """The codes ``text`` names in ``source`` (``e01-e03, e05``), in the source's order; every
    code when ``text`` is None."""
    ordered = sorted((e.code for e in source.episodes), key=files.natural_order)
    if text is None:
        return ordered
    chosen: set[str] = set()
    for item in text.split(","):
        first, _, last = item.strip().partition("-")
        last = last or first
        if first not in ordered or last not in ordered:
            raise MediaError(
                "no episode of that code in the source", {"episodes": text}, code="unknown_episode"
            )
        start, end = ordered.index(first), ordered.index(last)
        if start > end:
            raise MediaError(
                "a range of episodes goes from the first to the last", {"episodes": text}
            )
        chosen.update(ordered[start : end + 1])
    return [code for code in ordered if code in chosen]


def _probe(
    project: Project,
    config: MediaConfig,
    outside: list[Path],
    wanted: dict[Path, EpisodeRef],
    *,
    session: prepare.SessionFactory,
) -> tuple[dict[EpisodeRef, MediaProbe], list[MediaError]]:
    """Read the tracks of the files in one session without the GPU, ``outside`` (the folder of
    the source, or nothing for a copy in the work) mounted once; each result kept in its
    ``probe.json``, each failure as its episode's error. An error that names no episode is
    raised by the batch rule."""
    found: dict[EpisodeRef, MediaProbe] = {}
    failures: list[MediaError] = []
    if not wanted:
        return found, failures
    try:
        with session(project, prepare.NO_VOLUME, outside=outside) as worker:
            for result in worker.media_probe(list(wanted)):
                ref = wanted[Path(result.source)]
                if result.ok:
                    tracks.write_probe(project, ref, result.data)
                    found[ref] = result.data
                else:
                    failures.append(guard.item_failure(project, config, ref, result))
    except WorkerError as exc:
        raise guard.batch_error(project, config, list(wanted.values()), exc) from None
    return found, failures


def _print_failures(failures: list[MediaError]) -> None:
    for error in failures:
        print(f"error: {error.render()}", file=sys.stderr)


def _selector_text(selector: Selector) -> str:
    parts = []
    if selector.language is not None:
        parts.append(f"language {json.dumps(selector.language)}")
    if selector.title_includes:
        parts.append(f"title_includes {json.dumps(list(selector.title_includes))}")
    if selector.title_excludes:
        parts.append(f"title_excludes {json.dumps(list(selector.title_excludes))}")
    return ", ".join(parts) or "any"


# -- media add --------------------------------------------------------------------------------


def _run_add(args: argparse.Namespace) -> int:
    project = _project(args)
    config = load_config(project)
    _reconcile(project)
    name = _identifier(args.name, "source")
    dub = _identifier(args.dub, "dub") if args.dub else name
    if any(source.name == name for source in config.sources):
        raise MediaError(
            "a source of that name is already in {path}: edit it there, or choose another name",
            {"source": name},
            code="source_exists",
            path=config_path(project),
        )
    folder = Path(args.folder).resolve()
    if not folder.is_dir():
        raise MediaError("{folder} is not a folder", code="no_folder", folder=folder)
    try:
        found = files.scan(folder, args.pattern)
    except OSError as exc:
        raise MediaError(
            "cannot read the folder {folder}", {"error": str(exc)}, project=project, folder=folder
        ) from None
    if not found:
        raise MediaError(
            "no episode file in {folder}",
            {"pattern": args.pattern} if args.pattern else None,
            code="no_episode",
            project=project,
            folder=folder,
        )
    codes = files.episode_codes([path.name for path in found])
    source = Source(
        name=name,
        folder=folder,
        pattern=args.pattern,
        access=args.access or "auto",
        dub=dub,
        language=args.language or project.language,
        story=args.story,
        separate=not args.no_separate,
        speaker=args.speaker,
        audio=Selector(),
        subtitles=(),
        episodes=tuple(Episode(code, "") for code in codes),
    )
    draft = config.with_source(source)
    entries: files.FileMap = {}
    owners: dict[str, str] = {}
    for path, code in zip(found, codes, strict=True):
        ref = EpisodeRef(name, code)
        with guard.guarded(project, draft, ref, "fingerprint_failed"):
            print_ = files.fingerprint(path)
            size = path.stat().st_size
        if print_ in owners:
            raise MediaError(
                f"the files of {Label(f'{name}:{owners[print_]}')} and {Label(str(ref))} "
                "have the same content: keep one of them in the folder",
                code="same_file",
            )
        owners[print_] = code
        entries[code] = files.FileEntry(path.name, size, print_)
    files.save_files(project, name, entries)
    source = dataclasses.replace(
        source, episodes=tuple(Episode(code, entries[code].fingerprint) for code in codes)
    )
    draft = config.with_source(source)
    refs = [EpisodeRef(name, code) for code in codes]
    factory = prepare.default_session()
    access.clean_leftovers(project, name)
    before = tracks.read_probe(project, refs[0])  # a reading left by a former source
    chosen = access.detect(project, draft, source, refs[0], session=factory)
    access.write_access(project, name, chosen)
    read_now = before is None and tracks.read_probe(project, refs[0]) is not None
    probes, failures, chosen = _probe_source(
        project, draft, found, refs, chosen, factory, read_now=read_now
    )
    access.write_access(project, name, chosen)
    proposal = tracks.propose(
        [probes[ref] for ref in refs if ref in probes], language=source.language
    )
    if proposal is not None:
        source = dataclasses.replace(source, audio=proposal[0], subtitles=proposal[1])
    save_config(project, config.with_source(source))

    print(
        f"source {name}: {len(refs)} episode(s), tied to no volume yet; "
        f"tracks read in {len(probes)}"
    )
    for ref in refs:
        shown = guard.show_name(project, draft, ref)
        print(f"  {ref}" + ("" if shown == str(ref) else f"  {shown}"))
    _print_access(chosen, found)
    _print_proposal(source, proposal)
    print(PATTERN_NOTE)
    _print_failures(failures)
    print(
        f"next: check the tracks with `fullcast media tracks {name}`, then tie the episodes to "
        f"volumes with `fullcast media assign {name} <episodes> <volume>`"
    )
    return 1 if failures else 0


def _probe_source(
    project: Project,
    config: MediaConfig,
    found: list[Path],
    refs: list[EpisodeRef],
    chosen: access.Access,
    factory: prepare.SessionFactory,
    *,
    read_now: bool,
) -> tuple[dict[EpisodeRef, MediaProbe], list[MediaError], access.Access]:
    """The tracks ``media add`` reads: every file through the mount (but the first when the
    detection read it: ``read_now``); the first file only through a copy, removed once read,
    the rate of that copy kept when the detection measured none."""
    first = refs[0]
    kept = tracks.read_probe(project, first) if read_now else None
    done = {first: kept} if kept is not None else {}
    if chosen.mode == "mount":
        wanted = {path: ref for path, ref in zip(found, refs, strict=True) if ref not in done}
        read, failures = _probe(
            project, config, [config.source(first.source).folder], wanted, session=factory
        )
        return {**done, **read}, failures, chosen
    if done:
        return done, [], chosen
    try:
        started = time.perf_counter()
        copy = access.copy_in(project, config, first)
        elapsed = time.perf_counter() - started
        if chosen.copy_bytes_per_second is None and elapsed > 0:
            rate = copy.stat().st_size / elapsed
            chosen = dataclasses.replace(chosen, copy_bytes_per_second=rate)
        read, failures = _probe(project, config, [], {copy: first}, session=factory)
    finally:
        access.drop_copy(project, first)
    return read, failures, chosen


def _duration(seconds: float) -> str:
    if seconds < 90:
        return f"{max(1, round(seconds))} s"
    return f"{round(seconds / 60)} min"


def _print_access(chosen: access.Access, found: list[Path]) -> None:
    if chosen.mode == "mount":
        how = "set" if chosen.reason == "forced" else "read through a mount"
        print(f"access: mount ({how}): the engine reads the episodes in their folder")
        return
    if chosen.reason == "forced":
        print(
            "access = copy: each episode is copied into the work while its tracks are read; "
            "only the tracks of the first episode are read now"
        )
    else:
        why = "a network drive" if chosen.reason == "network_path" else "it could not be mounted"
        print(
            f"access: copy: the container cannot read this folder ({why}); each episode will "
            "be copied into the work while its tracks are read, then the copy deleted; only "
            "the tracks of the first episode are read now"
        )
    largest, seconds = access.copy_cost(found, chosen)
    time_text = f"about {_duration(seconds)}" if seconds is not None else "an unmeasured time"
    room = f"{largest / _GB:.1f} GB" if largest >= _GB else f"{max(1, round(largest / _MB))} MB"
    print(f"cost: {room} free in addition during the preparation; {time_text} of copy per episode")
    print(f"advice: {MOVE_ADVICE if chosen.reason == 'network_path' else MOUNT_ADVICE}")


def _print_proposal(
    source: Source, proposal: tuple[Selector, tuple[SubtitleTrack, ...]] | None
) -> None:
    if proposal is None:
        print(
            "no track chooser fits every file: write [source.audio] (and [[source.subtitles]]) "
            "in media/media.toml"
        )
        return
    print(f"proposed audio track: {_selector_text(source.audio)}")
    for track in source.subtitles:
        print(f"proposed subtitle track ({track.role}): {_selector_text(track.selector)}")
    if not source.subtitles:
        print("no subtitle track proposed: add [[source.subtitles]] in media/media.toml")


# -- media tracks -----------------------------------------------------------------------------


def _track_line(track: Any, chosen: str | None, readable: bool) -> str:
    """A track; for an episode that is not readable, its title is hidden and a language label
    that is no code is shown as ``und``: both are free text the file writes."""
    text = f"    #{track.index} {track.kind} {track.codec}"
    if track.language:
        shown = readable or tracks.is_language_code(track.language)
        text += f" {track.language if shown else tracks.UNDETERMINED}"
    if track.channels:
        text += f" {track.channels}ch"
    if track.title:
        title = json.dumps(track.title, ensure_ascii=False)
        text += f" {title}" if readable else " (title hidden)"
    if tracks.is_image(track):
        text += " (picture: not read)"
    return text + (f"  <- {chosen}" if chosen else "")


def _run_tracks(args: argparse.Namespace) -> int:
    project = _project(args)
    config = load_config(project)
    _reconcile(project)
    source = config.source(args.source)
    refs = [EpisodeRef(source.name, code) for code in _episode_list(source, args.episodes)]
    probes = {ref: tracks.read_probe(project, ref) for ref in refs}
    wanted: dict[Path, EpisodeRef] = {}
    absent: list[EpisodeRef] = []
    for ref in refs:
        if probes[ref] is None:
            path = files.locate(project, config, ref)
            if path is None:
                absent.append(ref)
            else:
                wanted[path] = ref
    read, failures = _probe(
        project, config, [source.folder], wanted, session=prepare.default_session()
    )
    probes.update(read)
    refused = 0
    for ref in refs:
        episode = config.episode(ref)
        readable = is_readable(project, config, ref)
        shown = guard.show_name(project, config, ref)
        head = f"{ref} ({episode.volume or 'no volume'})"
        print(head + ("" if shown == str(ref) else f"  {shown}"))
        probe = probes[ref]
        if probe is None:
            print("    file not found in the folder" if ref in absent else "    tracks not read")
            continue
        chosen = tracks.choose(source, episode, probe)
        roles: dict[int, str] = {}
        for track, index in zip(source.subtitles, chosen.subtitles, strict=True):
            if index is not None:
                roles[index] = track.role
        for track in probe.tracks:
            mark = "audio" if track.index == chosen.audio and track.kind == "audio" else None
            if track.kind == "subtitle":
                mark = roles.get(track.index)
            print(_track_line(track, mark, readable))
        if chosen.problems:
            refused += 1
            print(f"    refused: {', '.join(chosen.problems)}")
    _print_failures(failures)
    print(
        f"{len(refs)} episode(s): {refused} refused, {len(absent)} file(s) not found, "
        f"{len(failures)} not read"
    )
    if refused:
        print(
            "next: fix the track choosers in media/media.toml, or set audio_stream or "
            "subtitle_streams on a refused episode, then run "
            f"`fullcast media tracks {source.name}` again"
        )
    else:
        print(
            "next: tie the episodes to volumes with "
            f"`fullcast media assign {source.name} <episodes> <volume>`"
        )
    return 1 if failures or absent else 0


# -- media assign -----------------------------------------------------------------------------


def _run_assign(args: argparse.Namespace) -> int:
    project = _project(args)
    config = load_config(project)
    _reconcile(project)
    source = config.source(args.source)
    codes = _episode_list(source, args.episodes)
    volume = None if args.volume == "none" else args.volume
    if volume is not None and not _VOLUME.fullmatch(volume):
        raise MediaError(
            "a volume is named like vol03, or none to tie the episodes to no volume",
            {"volume": args.volume},
            code="volume",
        )
    for code in codes:
        ref = EpisodeRef(source.name, code)
        config = config.with_episode(ref, dataclasses.replace(config.episode(ref), volume=volume))
    save_config(project, config)
    where = f"tied to {volume}" if volume else "tied to no volume"
    print(f"{source.name}: {len(codes)} episode(s) {where}: {', '.join(codes)}")
    print(STRADDLE_RULE)
    print(
        f"next: tie the other episodes of {source.name} the same way; "
        f"`fullcast media tracks {source.name}` shows the tracks each one uses"
    )
    return 0


# -- media prepare ----------------------------------------------------------------------------


def _run_prepare(args: argparse.Namespace) -> int:
    project = _project(args)
    config = load_config(project)
    _reconcile(project)
    source = config.source(args.source)
    codes = None if args.episodes is None else _episode_list(source, args.episodes)
    steps = tuple(step.strip() for step in args.steps.split(",") if step.strip())
    outcome = media_prepare.prepare(
        project, source.name, codes, steps=steps, force=args.force,
        session=prepare.default_session(),
    )  # fmt: skip
    if outcome.failed:
        print(
            "next: the errors.log of each failed episode says why; fix the cause, then run "
            f"`fullcast media prepare {source.name}` again: it resumes where it stopped"
        )
    elif outcome.alerts:
        print(
            "next: listen to the voice.flac of the episodes in alert before using them; "
            "an alert does not stop the work"
        )
    return 1 if outcome.failed else 0


# -- media status and media clean ------------------------------------------------------------

STATUS_STEPS = ("copy", "probe", "extract", "separate", "assemble", "transcribe")


def _folder_bytes(folder: Path) -> int:
    if not folder.is_dir():
        return 0
    return sum(path.stat().st_size for path in folder.rglob("*") if path.is_file())


def _megabytes(size: int) -> str:
    return f"{-(-size // _MB)} MB"


def _access_line(project: Project, source: Source) -> str:
    kept = access.read_access(project, source.name)
    if kept is None:
        return "access: not detected yet (media prepare detects it)"
    rate = kept.copy_bytes_per_second
    measured = f", copy at {rate / _MB:.0f} MB/s" if kept.mode == "copy" and rate else ""
    return f"access: {kept.mode} ({kept.reason}{measured})"


def _episode_status(project: Project, config: MediaConfig, ref: EpisodeRef, separator: str) -> str:
    """One line of numbers, codes and identifiers only: it is shown for a hidden episode too."""
    found = state.read_state(project, ref)
    volume = config.episode(ref).volume or "none"
    parts = []
    for name in STATUS_STEPS:
        step = found.step(name)
        if not step.state:
            continue
        text = f"{name} {step.state}"
        if step.state == "failed" and step.code:
            text += f" ({step.code})"
        if name == "separate" and step.limited:
            text += f" ({step.limited} slice(s) over full scale)"
        parts.append(text)
    line = f"  {ref} [{volume}]: {', '.join(parts) or 'not prepared'}"
    if found.missing:
        line += "; file missing"
    if found.alerts:
        line += f"; alerts: {', '.join(found.alerts)}"
    if found.separator:
        line += f"; separator {found.separator}"
        if found.separator != separator:
            line += f" (media.toml asks {separator}: to prepare again)"
    room = _folder_bytes(paths.episode_dir(project, ref))
    room += _folder_bytes(paths.private_episode_dir(project, ref))
    return line + f"; {_megabytes(room)}"


def _run_status(args: argparse.Namespace) -> int:
    project = _project(args)
    config = load_config(project)
    _reconcile(project)
    sources = [config.source(args.source)] if args.source else list(config.sources)
    if not sources:
        print("no source yet: `fullcast media add` declares one")
        return 0
    separator = config.prepare.separator
    for source in sources:
        room = _folder_bytes(paths.source_dir(project, source.name))
        room += _folder_bytes(paths.private_source_dir(project, source.name))
        print(f"{source.name}: {len(source.episodes)} episode(s), {_megabytes(room)}; "
              f"{_access_line(project, source)}")  # fmt: skip
        for code in _episode_list(source, None):
            print(_episode_status(project, config, EpisodeRef(source.name, code), separator))
    return 0


def _run_clean(args: argparse.Namespace) -> int:
    """Remove the heavy tracks of episodes; only files of their folders under ``build/media/``,
    never ``clips/``, never ``media/`` nor ``media-store/``, never the source's folder."""
    project = _project(args)
    config = load_config(project)
    _reconcile(project)
    source = config.source(args.source)
    names = [media_prepare.MIX_NAME]
    if args.rest or args.all:
        names.append(media_prepare.REST_NAME)
    if args.all:
        names.append(media_prepare.VOICE_NAME)
    removed = freed = 0
    for code in _episode_list(source, args.episodes):
        folder = paths.episode_dir(project, EpisodeRef(source.name, code))
        for path in (folder / name for name in names):
            if path.is_file():
                freed += path.stat().st_size
                path.unlink()
                removed += 1
    listed = ", ".join(names)
    print(
        f"{source.name}: {removed} file(s) removed ({listed}), {_megabytes(freed)} freed; "
        "the clips, media/ and media-store/ are never touched"
    )
    if args.all:
        print(f"next: `fullcast media prepare {source.name}` makes the voice again when needed")
    return 0


# -- the parser -------------------------------------------------------------------------------


def register(subparsers: Any) -> None:
    """Register ``fullcast media``."""
    parser = subparsers.add_parser(
        "media", help="declare dubbed episodes to find voices in, and tie them to volumes"
    )
    steps = parser.add_subparsers(dest="step", metavar="<step>", required=True)
    add = steps.add_parser(
        "add", help="declare a folder of episodes as a source: fingerprints, tracks, choosers"
    )
    add.add_argument("name", help="the source's name: lowercase letters, digits and dashes")
    add.add_argument("folder", help="the folder of its episode files (may be outside the work)")
    add.add_argument("--pattern", help="which files are episodes (*.mkv); never put a title")
    add.add_argument("--dub", help="its dub group (one cast, one recording); default: its name")
    add.add_argument("--language", help="the language of its dub; default: the work's")
    add.add_argument(
        "--story",
        choices=STORIES,
        default="book",
        help="other: the source tells nothing of this book (never hidden)",
    )
    add.add_argument(
        "--no-separate", action="store_true", help="a clean recording: no music to separate"
    )
    add.add_argument("--speaker", metavar="LABEL", help="the whole source is this one voice")
    add.add_argument(
        "--access",
        choices=[mode for mode in ACCESS if mode != "auto"],
        help="how the engine reads the folder: mount or copy (default: detected)",
    )
    add.set_defaults(handler=_run_add)
    show = steps.add_parser("tracks", help="the tracks of each episode and what is chosen")
    show.add_argument("source", help="the source's name")
    show.add_argument("episodes", nargs="?", help="episodes such as e01-e03,e05 (default: all)")
    show.set_defaults(handler=_run_tracks)
    assign = steps.add_parser("assign", help="tie episodes to a volume (or to none)")
    assign.add_argument("source", help="the source's name")
    assign.add_argument("episodes", help="episodes such as e01-e03,e05")
    assign.add_argument("volume", help="a volume such as vol03, or none")
    assign.set_defaults(handler=_run_assign)
    ready = steps.add_parser(
        "prepare", help="extract, separate and transcribe the episodes, resumed where it stopped"
    )
    ready.add_argument("source", help="the source's name")
    ready.add_argument("episodes", nargs="?", help="episodes such as e01-e03,e05 (default: all)")
    ready.add_argument(
        "--steps",
        default=",".join(media_prepare.PREPARE_STEPS),
        help="the steps to run, among probe,extract,separate,transcribe (default: all)",
    )
    ready.add_argument(
        "--force", action="store_true", help="make the steps again, even when they are current"
    )
    ready.set_defaults(handler=_run_prepare)
    status = steps.add_parser("status", help="where the preparation of each episode stands")
    status.add_argument("source", nargs="?", help="the source's name (default: every source)")
    status.set_defaults(handler=_run_status)
    clean = steps.add_parser("clean", help="remove the heavy tracks of prepared episodes")
    clean.add_argument("source", help="the source's name")
    clean.add_argument("episodes", nargs="?", help="episodes such as e01-e03,e05 (default: all)")
    clean.add_argument("--rest", action="store_true", help="also remove rest.flac")
    clean.add_argument("--all", action="store_true", help="also remove rest.flac and voice.flac")
    clean.set_defaults(handler=_run_clean)
    for step in (add, show, assign, ready, status, clean):
        step.add_argument("--project", help="project folder (default: search upwards from here)")
