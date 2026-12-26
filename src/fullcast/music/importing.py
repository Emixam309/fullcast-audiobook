"""``fullcast music import TABLE``: transitions heard and decided elsewhere, from a table.

The table (skills/reference/music.md, "Importing transitions decided elsewhere") is tab-separated
UTF-8 with a header row; one row is one transition with its own state: the import never decides a
state, it writes the one the row carries. The whole table is checked first and nothing is
written while one row is wrong; a row on a track not decoded yet is held (counted, not written)
and a later run takes it in.

Against the register, each row is judged against every entry near it (``registry._all_near``):
an entry already decided stands (the row agrees or disagrees with it, nothing changes); a
proposed entry at the same points and fade is decided by a kept or refused row; otherwise the
row is added, origin ``imported``. The same table imported twice writes once.

A kept row's sound heard is copied under ``music/imported/`` (named by the digest of its bytes,
never written over) and becomes the entry's ``listen``. The digest of its samples and the place
of its splices come from the worker (``music_splice`` mode ``heard``), in one session, opened
only when a kept row with a sound is written. That sound was not made from this project's
decodings: its ``pcm`` is empty, so its check (``proofs.verify``, the rendering) goes by the
rule of a changed decoding (tolerance), never by the strict rounding rule alone.
"""

from __future__ import annotations

import hashlib
import json
import re
import secrets
import shutil
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import datetime
from pathlib import Path

from fullcast.music import paths, placing
from fullcast.music.library import Library, load_library
from fullcast.music.paths import MusicError
from fullcast.music.registry import (
    KINDS,
    LISTEN_FORMS,
    ODD_SHAPES,
    SHAPES,
    STATES,
    Candidate,
    Fade,
    Registry,
    Transition,
    _all_near,
    _fade_span,
    _inside,
    _now,
    _transition_id,
    load_registry,
    update_registry,
)
from fullcast.music.sessions import NO_VOLUME, SessionFactory
from fullcast.project import Project
from fullcast.spoilers import replace_file

COLUMNS = ("track", "kind", "to_track", "to_ending", "from", "to", "fade", "shape", "splice",
           "state", "heard", "heard_form", "heard_before_s", "heard_after_s", "decided_at",
           "remark")  # fmt: skip
REQUIRED = ("track", "kind", "fade", "shape", "state")
SPLICES = ("centred", "overlap")
IMPORTED_DIR = Path("music") / "imported"
# The kinds each listening form suits (as fullcast.worker.music_listen, which the host may
# not import).
FORM_KINDS = {"splice": ("loop", "jump", "cross"), "entry": ("entry",), "stop": ("stop",),
              "loop3": ("loop",)}  # fmt: skip
CATEGORIES = ("added", "decided", "already there", "agreeing", "disagreeing")

_INTEGER = re.compile(r"-?\d+")
_TRACK = re.compile(r"t\d+")


@dataclass(frozen=True)
class Row:
    line: int
    candidate: Candidate
    state: str
    heard: Path | None = None
    form: str | None = None
    before_s: float | None = None
    after_s: float | None = None
    decided_at: str | None = None
    remark: str | None = None


@dataclass
class Imported:
    """What an import did (or, with ``dry_run``, would do)."""

    counts: Counter = field(default_factory=Counter)  # (category, kind, state) -> rows
    disagreeing: list[tuple[str, str, str, int]] = field(default_factory=list)
    held: list[int] = field(default_factory=list)  # lines on a track not decoded
    held_tracks: set[str] = field(default_factory=set)
    unmeasured: dict[int, str] = field(default_factory=dict)  # line -> worker error code
    copied: int = 0
    ignored_heard: int = 0
    kept_heard: list[str] = field(default_factory=list)  # ids now kept with a sound heard


# -- the table ---------------------------------------------------------------------------------


def _track(value: str, library: Library) -> str | None:
    if _TRACK.fullmatch(value):
        return value if any(t.id == value for t in library.tracks) else None
    return next((t.id for t in library.tracks for f in t.files if f.path == value), None)


def _integer(value: str, name: str, wrong: list[str]) -> int | None:
    if value == "":
        return None
    if not _INTEGER.fullmatch(value):
        wrong.append(f"{name}: expected an integer of samples")
        return None
    return int(value)


def _seconds(value: str, name: str, wrong: list[str]) -> float | None:
    try:
        seconds = float(value)
    except ValueError:
        seconds = -1.0
    if not seconds >= 0:
        wrong.append(f"{name}: expected seconds >= 0")
        return None
    return seconds


def _row(cells: dict[str, str], line: int, library: Library, folder: Path,
         wrong: list[str]) -> tuple[Row | None, bool]:  # fmt: skip
    """The row of ``cells`` (None when it is wrong, its faults in ``wrong``), and whether its
    tracks are all decoded."""
    for name in REQUIRED:
        if cells.get(name, "") == "":
            wrong.append(f"{name}: required")
    if wrong:
        return None, True
    kind, state, shape = cells["kind"], cells["state"], cells["shape"]
    splice = cells.get("splice") or "centred"
    if kind not in KINDS:
        wrong.append(f"kind: expected one of {', '.join(KINDS)}")
    if state not in STATES:
        wrong.append(f"state: expected one of {', '.join(STATES)}")
    if shape not in SHAPES:
        wrong.append(f"shape: expected one of {', '.join(SHAPES)}")
    if splice not in SPLICES:
        wrong.append(f"splice: expected one of {', '.join(SPLICES)}")
    elif splice == "overlap" and shape not in ODD_SHAPES:
        wrong.append(f"splice overlap: the shape is one of {', '.join(ODD_SHAPES)}")
    if cells.get("to_ending", "") not in ("", "yes"):
        wrong.append("to_ending: expected yes or nothing")
    track = _track(cells["track"], library)
    if track is None:
        wrong.append("track: not in the catalogue")
    to_track = None
    if cells.get("to_track"):
        to_track = _track(cells["to_track"], library)
        if to_track is None:
            wrong.append("to_track: not in the catalogue")
    from_ = _integer(cells.get("from", ""), "from", wrong)
    to = _integer(cells.get("to", ""), "to", wrong)
    fade = _integer(cells["fade"], "fade", wrong)
    decided_at = cells.get("decided_at") or None
    if decided_at is not None:
        try:
            datetime.fromisoformat(decided_at)
        except ValueError:
            wrong.append("decided_at: expected a date such as 2026-10-13")
    heard = form = before = after = None
    if state == "kept" and cells.get("heard"):
        heard = folder / cells["heard"]
        if not heard.is_file():
            wrong.append("heard: no such file")
        form = cells.get("heard_form", "")
        if form not in LISTEN_FORMS:
            wrong.append(f"heard_form: expected one of {', '.join(LISTEN_FORMS)}")
        elif kind in KINDS and kind not in FORM_KINDS[form]:
            wrong.append(f"heard_form: a {kind} is not heard as {form}")
        before = _seconds(cells.get("heard_before_s", ""), "heard_before_s", wrong)
        after = _seconds(cells.get("heard_after_s", ""), "heard_after_s", wrong)
    if wrong:
        return None, True
    if splice == "overlap":  # skills/reference/music.md, Fade shapes of a change: "by overlap"
        if from_ is not None:
            from_ -= fade - fade // 2
        if to is not None:
            to += fade // 2
    candidate = Candidate(kind, track, to_track, from_, to, Fade(fade, shape),
                          to_ending=cells.get("to_ending") == "yes")  # fmt: skip
    wrong.extend(_fade_span(candidate))
    tracks = [library.get(t) for t in (track, to_track) if t is not None]
    decoded = all(t.decoded is not None for t in tracks)
    if decoded and not wrong:
        wrong.extend(_inside(candidate, library))
    if wrong:
        return None, decoded
    remark = cells.get("remark") or None
    return Row(line, candidate, state, heard, form, before, after, decided_at, remark), decoded


def read_table(table: Path, library: Library) -> tuple[list[Row], list[Row], int]:
    """The rows of ``table`` whose tracks are decoded, those held (a track not decoded), and
    how many rows not kept carry a sound heard (ignored). ``MusicError`` names every fault,
    line by line, and nothing is taken."""
    try:
        text = table.read_text(encoding="utf-8-sig")
    except FileNotFoundError:
        raise MusicError("the table {path} is not there", path=table) from None
    except UnicodeDecodeError:
        raise MusicError("the table {path} is not UTF-8 text", path=table) from None
    lines = [(n, line.rstrip("\r")) for n, line in enumerate(text.split("\n"), 1)]
    lines = [(n, line) for n, line in lines if line.strip()]
    if not lines:
        raise MusicError("the table {path} is empty: a header row is expected", path=table)
    header = [name.strip() for name in lines[0][1].split("\t")]
    problems = [f"header: unknown column {name!r}; allowed: {', '.join(COLUMNS)}"
                for name in header if name not in COLUMNS]  # fmt: skip
    problems += [f"header: column {name} given twice" for name in set(header)
                 if header.count(name) > 1]  # fmt: skip
    problems += [f"header: column {name} is required" for name in REQUIRED if name not in header]
    if problems:
        raise MusicError("the table {path}: {count} problem(s); nothing imported", problems,
                         path=table, count=len(problems))  # fmt: skip
    rows: list[Row] = []
    held: list[Row] = []
    ignored = 0
    for number, line in lines[1:]:
        values = line.split("\t")
        if len(values) > len(header):
            problems.append(f"line {number}: {len(values)} cells for {len(header)} columns")
            continue
        cells = dict(zip(header, (v.strip() for v in values), strict=False))
        wrong: list[str] = []
        row, decoded = _row(cells, number, library, table.parent, wrong)
        problems += [f"line {number}: {w}" for w in wrong]
        if row is None:
            continue
        if row.state != "kept" and cells.get("heard"):
            ignored += 1
        (rows if decoded else held).append(row)
    if problems:
        raise MusicError("the table {path}: {count} problem(s); nothing imported", problems,
                         path=table, count=len(problems))  # fmt: skip
    return rows, held, ignored


# -- against the register ----------------------------------------------------------------------


def _judge(registry: Registry, rows: list[Row], listens: dict[int, dict], at: str,
           done: Imported | None = None) -> tuple[Registry, list[Row]]:  # fmt: skip
    """The register with ``rows`` taken in (pure), and the kept rows with a sound heard that it
    writes. ``done`` gets the counts."""
    done = done if done is not None else Imported()
    done.counts.clear()
    done.disagreeing.clear()
    done.kept_heard.clear()
    entries, number = list(registry.entries), registry.next
    sounding: list[Row] = []
    for row in rows:
        c = row.candidate
        key = (c.kind, row.state)
        found = _all_near(Registry(tuple(entries), number), c.kind, c.track, c.to_track,
                          c.from_, c.to)  # fmt: skip
        decided = [e for e in found if e.state != "proposed"]
        if decided:
            if row.state == "proposed":
                done.counts[("already there", *key)] += 1
            elif any(e.state == row.state for e in decided):
                done.counts[("agreeing", *key)] += 1
            else:
                done.counts[("disagreeing", *key)] += 1
                done.disagreeing.append((decided[0].id, decided[0].state, row.state, row.line))
            continue
        same = [e for e in found if (e.from_, e.to, e.fade) == (c.from_, c.to, c.fade)]
        if same and row.state == "proposed":
            done.counts[("already there", *key)] += 1
            continue
        listen = listens.get(row.line)
        if row.heard is not None:
            sounding.append(row)
        if same:
            index = entries.index(same[0])
            target = same[0]
            entries[index] = replace(
                target, state=row.state, decided_at=row.decided_at or at, remark=row.remark,
                listen=target.listen if target.listen is not None else listen,
            )  # fmt: skip
            done.counts[("decided", *key)] += 1
            if row.state == "kept" and entries[index].listen is not None:
                done.kept_heard.append(target.id)
            continue
        entry = Transition(
            id=_transition_id(number), kind=c.kind, track=c.track, to_track=c.to_track,
            from_=c.from_, to=c.to, fade=c.fade, to_ending=c.to_ending, origin="imported",
            state=row.state, proposed_at=at,
            decided_at=None if row.state == "proposed" else row.decided_at or at,
            remark=row.remark, listen=listen if row.state == "kept" else None,
        )  # fmt: skip
        entries.append(entry)
        number += 1
        done.counts[("added", *key)] += 1
        if entry.listen is not None:
            done.kept_heard.append(entry.id)
    return Registry(tuple(entries), number), sounding


def _digest(path: Path) -> str:
    sha = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            sha.update(block)
    return sha.hexdigest()


def _copy(project: Project, source: Path) -> tuple[Path, bool]:
    """Where ``source`` is kept in the project, and whether it was copied now (a file already
    of that name is never written over)."""
    target = project.root / IMPORTED_DIR / f"{_digest(source)}{source.suffix.lower()}"
    if target.exists():
        return target, False
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.parent / f"{target.name}.{secrets.token_hex(8)}.tmp"
    try:
        shutil.copyfile(source, temporary)
        replace_file(temporary, target)
    finally:
        temporary.unlink(missing_ok=True)
    return target, True


def _decodings(project: Project, library: Library, row: Row) -> dict[str, dict]:
    c = row.candidate
    return {t: {"decoded": paths.relative(project, paths.decoded_path(project, t)),
                "pcm_sha256": library.get(t).decoded.pcm_sha256}
            for t in (c.track, c.to_track) if t is not None}  # fmt: skip


def _measure(project: Project, open_session: SessionFactory, library: Library,
             sounding: list[Row], done: Imported) -> dict[int, dict]:  # fmt: skip
    """Copy the sounds heard of ``sounding`` into the project and have the worker measure them:
    the ``listen`` of each row measured, by line."""
    from fullcast.worker.protocol import MusicSpliceItem

    items, media = [], {}
    for row in sounding:
        target, copied = _copy(project, row.heard)
        done.copied += copied
        c = row.candidate
        media[row.line] = paths.relative(project, target)
        spec = {"mode": "heard", "tracks": _decodings(project, library, row),
                "transition": {"id": "import", "kind": c.kind, "track": c.track,
                               "to_track": c.to_track, "from": c.from_, "to": c.to,
                               "fade": {"samples": c.fade.samples, "shape": c.fade.shape}},
                "media": media[row.line], "form": row.form, "before_s": row.before_s,
                "after_s": row.after_s}  # fmt: skip
        items.append(MusicSpliceItem(f"line{row.line}", json.dumps(spec, sort_keys=True)))
    by_item = {f"line{row.line}": row for row in sounding}
    listens: dict[int, dict] = {}
    with open_session(project, NO_VOLUME) as session:
        for result in session.music_splice(items):
            row = by_item[result.item]
            if not result.ok:
                done.unmeasured[row.line] = result.error_code or "failed"
                continue
            listens[row.line] = {
                "media": media[row.line], "pcm_sha256": result.data.pcm_sha256,
                "form": row.form, "splices": list(result.data.splices),
                "before_s": row.before_s, "after_s": row.after_s,
                "geometry": placing.GEOMETRY, "pcm": {},
            }  # fmt: skip
    return listens


def import_table(project: Project, table: Path, open_session: SessionFactory, *,
                 dry_run: bool = False) -> Imported:  # fmt: skip
    """Take the transitions of ``table`` into the register (module docstring); with
    ``dry_run``, the same counts, nothing written, nothing copied, no worker."""
    paths.require_music(project)
    library = load_library(project)
    rows, held, ignored = read_table(table, library)
    done = Imported(ignored_heard=ignored)
    done.held = [row.line for row in held]
    done.held_tracks = {t for row in held for t in (row.candidate.track, row.candidate.to_track)
                        if t is not None and library.get(t).decoded is None}  # fmt: skip
    at = _now()
    _, sounding = _judge(load_registry(project), rows, {}, at, done)
    if dry_run:
        found = {project.root / IMPORTED_DIR / f"{_digest(r.heard)}{r.heard.suffix.lower()}"
                 for r in sounding}  # fmt: skip
        done.copied = sum(not path.exists() for path in found)
        return done
    listens = _measure(project, open_session, library, sounding, done) if sounding else {}
    taken = [row for row in rows if row.line not in done.unmeasured]
    update_registry(project, lambda registry: _judge(registry, taken, listens, at, done)[0])
    return done


def report(done: Imported, out: Callable[[str], None]) -> None:
    """The counts by kind and by state, then the disagreements, the rows held and the sounds:
    ids, line numbers, numbers and codes only."""
    for category in CATEGORIES:
        found = {(k, s): n for (c, k, s), n in sorted(done.counts.items()) if c == category}
        detail = ", ".join(f"{k} {s} {n}" for (k, s), n in found.items())
        out(f"{category}: {sum(found.values())}" + (f" ({detail})" if detail else ""))
    for ident, theirs, ours, line in done.disagreeing:
        out(f"  {ident} is {theirs} in the register, {ours} on line {line}: the register's "
            "decision stands")  # fmt: skip
    if done.held:
        out(f"held (a track not decoded): {len(done.held)} on line(s) "
            f"{' '.join(map(str, done.held))}; decode with fullcast music analyze "
            f"{' '.join(sorted(done.held_tracks))}, then import again")  # fmt: skip
    for line, code in sorted(done.unmeasured.items()):
        out(f"line {line}: its sound heard could not be measured ({code}): held")
    out(f"heard files copied: {done.copied}; sounds on rows not kept, ignored: "
        f"{done.ignored_heard}")  # fmt: skip
    if done.kept_heard:
        out(f"{len(done.kept_heard)} kept transition(s) with their sound heard, to check: "
            "fullcast music check --sounds")  # fmt: skip


__all__ = ["COLUMNS", "Imported", "Row", "import_table", "read_table", "report"]
