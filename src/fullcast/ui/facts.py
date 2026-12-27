"""What a volume's card says beyond ``standing`` and too slow for an answer: its voices (how
many, missing, to approve), the places of it to listen to, how much of it its music covers, and
the first step a run of the chain would do again, with its automatic retakes and without.

An answer gives what is known so far (``card``) and has it looked at again (``look``) in a
thread of its own, at most every ``LOOK_EVERY``. The thread calls what the volume's own views
call, which keep their results under the sizes and times of the files read: a look that finds
nothing changed costs a few ``stat``. It gives way to every request. Until a volume's first
look its facts are said to be checked (``standing.CHECKING``), never zero.

Not beside a work of any volume: the takes to listen to (each take made changes the folder they
are kept under), the volumes past the boundary, and the step a run would start from. What was
known of them is kept meanwhile. A volume the server is still making ready (``warmup``) is
looked at once that is done, so that nothing is counted twice at once.

Counts and fixed words only, but for ``listen["chapter"]``, which the caller gives for a volume
read only.
"""

from __future__ import annotations

import contextlib
import os
import threading
import time
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Any

from fullcast import filememo
from fullcast.engine.keys import TAKES_DIR
from fullcast.produce_state import STATE_DIR
from fullcast.project import Project
from fullcast.spoilers import FullcastError, Label
from fullcast.ui.standing import CHECKING, GIVE_WAY, KNOWN, UNKNOWN

LOOK_EVERY = 15.0  # seconds between two looks
SOON = 1.0  # the same for a volume left out of the last one

_lock = threading.Lock()
_known: dict[tuple[str, str], dict[str, Any]] = {}  # (root, volume) -> its facts by name
# (root, volume) -> the stamp of its files, and what ``_next_steps`` found
_starts: dict[tuple[str, str], tuple[Any, tuple[Label, Label]]] = {}
_ended: dict[str, float] = {}  # root -> when its last look ended
_looking: set[str] = set()
_writes = 0  # what the page wrote since it started (``poke``)


def card(project: Project, volume: str) -> dict[str, Any]:
    """The facts of ``volume`` as last known."""
    from fullcast.music import paths

    restricted = project.is_restricted(volume)
    with _lock:
        found = dict(_known.get((str(project.root), volume), {}))
    has_music = paths.has_music(project)
    plain, no_retakes = (None if restricted else found.get("next_step")) or (None, None)
    return {
        "voices": found.get("voices", {"known": CHECKING}),
        # its takes cannot be heard here: nothing of it waits for the owner's ear
        "listen": None if restricted else found.get("listen", {"known": CHECKING}),
        "music": found.get("music", {"known": CHECKING}) if has_music else None,
        "next_step": plain,
        "next_step_no_retakes": no_retakes,
    }


def starts_now(project: Project, volume: str) -> tuple[Label, Label] | None:
    """The two starts of ``volume`` (``_next_steps``) by the files as they are now. None when
    nothing tells, or for a volume past the boundary, as ``next_step`` is not told of it."""
    if project.is_restricted(volume):
        return None
    try:
        return _next_steps(project, volume)
    except (FullcastError, OSError, ValueError):  # ``fullcast check`` says why
        return None


def poke() -> None:
    """The page wrote something: the next answer has the volumes looked at again."""
    global _writes
    with _lock:
        _writes += 1
        _ended.clear()


def look(project: Project, volumes: Iterable[str], busy: Callable[[], bool],
         at_work: Callable[[], bool]) -> None:  # fmt: skip
    """Have ``volumes`` looked at again, unless it was done lately; never waits."""
    root, volumes = str(project.root), tuple(volumes)
    with _lock:
        since = time.monotonic() - _ended[root] if root in _ended else LOOK_EVERY
        if since < LOOK_EVERY:  # only those not looked at yet, and not at every answer
            volumes = tuple(v for v in volumes if (root, v) not in _known)
        if root in _looking or not volumes or since < SOON:
            return
        _looking.add(root)
    threading.Thread(target=_look, args=(project, volumes, busy, at_work), daemon=True).start()


def _look(project: Project, volumes: tuple[str, ...], busy: Callable[[], bool],
          at_work: Callable[[], bool]) -> None:  # fmt: skip
    from fullcast.ui import warmup

    root, writes = str(project.root), _writes
    try:
        # the volumes read first; those past the boundary, planned by nobody else, last
        for volume in sorted(volumes, key=project.is_restricted):
            restricted = project.is_restricted(volume)
            if warmup.is_waiting(project, None if restricted else volume):
                continue
            for name, find in FACTS:
                while busy():
                    time.sleep(GIVE_WAY)
                _find(project, volume, name, find, at_work)
    finally:
        with _lock:
            _looking.discard(root)
            if writes == _writes:  # else what was looked at may be from before the write
                _ended[root] = time.monotonic()


def _find(project: Project, volume: str, name: str, find: Callable[[Project, str], Any],
          at_work: Callable[[], bool]) -> None:  # fmt: skip
    """Look at one fact, or leave it as it was when a work is under way (the module's rule)."""
    restricted = project.is_restricted(volume)
    if restricted and name in ("listen", "next_step"):
        return
    if (restricted or name in ("listen", "next_step")) and at_work():
        return
    try:
        with filememo.keeping(once=True):
            value = find(project, volume)
    except Exception:  # noqa: BLE001 - `fullcast check` says what is wrong with the volume
        value = None if name == "next_step" else {"known": UNKNOWN}
    with _lock:
        _known.setdefault((str(project.root), volume), {})[name] = value


def _voices(project: Project, volume: str) -> dict[str, Any]:
    """``missing``: who speaks and has no voice; ``incomplete``: voices whose references are
    not all there; ``to_approve``: those the volume waits for the owner's approval of;
    ``refused``: those the owner refused, whose approval is not waited for."""
    from fullcast.ui import voices_api

    folder = project.annotations_dir / volume
    if not folder.is_dir() or not any(folder.glob("*.json")):
        return {"known": KNOWN, "count": 0, "missing": 0, "incomplete": 0, "to_approve": 0,
                "refused": 0}  # fmt: skip
    found = voices_api.analysis_of(project, volume)
    if found.error is not None:
        return {"known": UNKNOWN}
    incomplete = [v for v in found.voices if any(
        f.get("level") == "error" and f.get("code") != "approval" for f in v.findings)]  # fmt: skip
    return {
        "known": KNOWN,
        "count": len(found.voices),
        "missing": len(found.unvoiced),
        "incomplete": len(incomplete),
        "to_approve": sum(
            v.required and v.state not in ("approved", "refused") for v in found.voices
        ),
        "refused": sum(v.state == "refused" for v in found.voices),
    }


def _listen(project: Project, volume: str) -> dict[str, Any]:
    """The places to listen to, as the Takes view counts them, and the chapter with the most."""
    from fullcast.ui import takes_api

    _, audit = takes_api.audit_of(project, volume)
    judge = takes_api.Judge(project, volume)
    counts = {}
    for name in takes_api.chapter_names(project, volume):
        chapter = takes_api.load_chapter(project, volume, name)
        counts[name] = takes_api.listen_of(project, volume, chapter, audit, judge).count
    most = max(counts, key=lambda name: counts[name], default=None)
    return {"known": KNOWN, "count": sum(counts.values()),
            "chapter": most if most is not None and counts[most] else None}  # fmt: skip


def _music(project: Project, volume: str) -> dict[str, Any]:
    """How many chapters are bookends, and the share of the mixed chapters under music."""
    from fullcast.music import bookends, mixes, paths
    from fullcast.text.chapters import volume_chapters

    if not paths.has_music(project):
        return {"known": KNOWN, "bookends": 0, "coverage": None}
    total = covered = 0.0
    for chapter in volume_chapters(project, volume):
        try:
            mix = mixes.read_mix(project, volume, chapter)
        except (FullcastError, OSError, ValueError):
            continue  # the Music view says so
        if mix is not None:
            total += mix.seconds
            covered += mix.seconds * mix.coverage
    return {"known": KNOWN, "bookends": len(bookends.bookend_chapters(project, volume)),
            "coverage": round(covered / total, 4) if total else None}  # fmt: skip


def _next_steps(project: Project, volume: str) -> tuple[Label, Label] | None:
    """The first step ``fullcast produce <volume>`` would do again, by its own fingerprints,
    then the same with ``--no-auto-retakes``; ``copy`` when only the copy to the library is left
    to look at; None when nothing tells. The two differ: a run records whether it had its
    automatic retakes, so a volume made without them starts at ``retakes`` when they are on."""
    from fullcast import produce

    root = Path(project.root)
    state = root / STATE_DIR / f"{volume}.json"
    if filememo.stamp(state) is None:
        return None
    stamp = _files_of(project, volume)
    key = (str(root), volume)
    with _lock:
        kept = _starts.get(key)
    if kept is not None and kept[0] == stamp:
        return kept[1]
    under = (project, stamp)  # the settings as well: this file is not read again by a command
    found = filememo.recall(root, "next step", volume, under)
    if found is filememo.MISSING:
        found = (_first_step(project, volume, produce.Options()),
                 _first_step(project, volume, produce.Options(auto_retakes=False)))  # fmt: skip
        filememo.remember(root, "next step", volume, under, found)
    with _lock:
        _starts[key] = (stamp, found)
    return found


def _first_step(project: Project, volume: str, options: Any) -> Label:
    from fullcast import produce

    run = produce._Run(project, volume, options, open_session=produce._default_session(),
                       out=lambda _line: None, clock=time.monotonic, sleep=time.sleep,
                       progress=produce.Progress())  # fmt: skip
    steps = [name for name in produce._steps(options)[0] if name != "copy"]
    return Label(next((s for s in steps if (now := run.fp(s)) is None
                       or now != run.state.fingerprint(s)), "copy"))  # fmt: skip


def _files_of(project: Project, volume: str) -> tuple[Any, ...]:
    """The sizes and times of everything the fingerprints of the steps look at (``produce``,
    ``mixes.chapter_print``), looked at instead of read: a file they read that were missing
    here would leave an old answer. The takes by their folder alone, which each one made or
    replaced changes."""
    from fullcast.assembly import m4b
    from fullcast.assembly.chapter import CHAPTERS_DIR
    from fullcast.assembly.relisten import RELISTEN_DIR
    from fullcast.casting.cast import Cast
    from fullcast.engine.retakes import Retakes
    from fullcast.music import paths
    from fullcast.quality.audit_command import AUDIT_DIR
    from fullcast.review.requests import RequestStore

    root = Path(project.root)
    music = paths.music_dir(project)
    trees = [project.annotations_dir / volume, project.text_dir / volume,
             root / CHAPTERS_DIR / volume, root / RELISTEN_DIR / volume, root / AUDIT_DIR,
             root / m4b.COVERS_DIR, paths.bookends_plan_path(project, volume).parent,
             paths.sheet_path(project, "t").parent, paths.decoded_path(project, "t").parent,
             RequestStore(project).base]  # fmt: skip
    files = [root / TAKES_DIR, root / STATE_DIR / f"{volume}.json",
             root / STATE_DIR / f"{volume}.plan.json", Retakes.path_for(project, volume),
             m4b.book_path(project, volume)]  # fmt: skip
    try:
        cast = Cast.load(project, volume)
    except FullcastError:
        cast = None  # cast.json itself is among the files of the project
    for voice in cast.voices.values() if cast is not None else ():
        for relative in voice.refs.values():
            ref = cast.ref_path(relative)
            files += [ref, ref.with_suffix(".txt")]
        lora = cast.lora_path(voice)
        if lora is not None:
            trees.append(lora)
    found = [(str(path), filememo.stamp(path)) for path in dict.fromkeys(files)]
    if cast is not None:
        found += [(f"refused {name}", told["id"]) for name, told in cast.refused.items()]
    found += [entry for folder in (root, music) for entry in _listed(folder, deep=False)]
    found += [entry for folder in dict.fromkeys(trees) for entry in _listed(folder)]
    return tuple(found)


def _listed(folder: Path, *, deep: bool = True) -> list[tuple[str, Any]]:
    """The files of ``folder`` (of its folders too when ``deep``) with their sizes and times,
    from its listing: one look per folder, not per file."""
    try:
        with os.scandir(folder) as entries:
            inside = sorted(entries, key=lambda entry: entry.name)
    except OSError:
        return []
    found: list[tuple[str, Any]] = []
    for entry in inside:
        if entry.is_dir():
            found += _listed(Path(entry.path)) if deep else []
            continue
        with contextlib.suppress(OSError):  # gone since the listing
            seen = entry.stat()
            found.append((entry.path, (seen.st_size, seen.st_mtime_ns)))
    return found


FACTS: tuple[tuple[str, Callable[[Project, str], Any]], ...] = (
    ("voices", _voices), ("listen", _listen), ("music", _music), ("next_step", _next_steps),
)  # fmt: skip
