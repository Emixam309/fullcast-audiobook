"""``fullcast vault view``: the reading view written to ``vault/``, and its manifest.

The view is composed from the merged copies of the volumes read, through the hold, then
written. Only the files it produced are rewritten or removed: those of its manifest
(``vault/.fullcast-view.json``), or, when the manifest is missing or damaged, those that bear
``GENERATED_MARK`` in their header. ``.obsidian/`` and the owner's own notes are never touched;
a generated file the owner edited is copied to ``build/private/vault/edited/`` before it is
rewritten or removed. Nothing of the manifest reflects a volume not read.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import re
import secrets
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

from fullcast import spoilers
from fullcast.languages import get_language
from fullcast.project import Project
from fullcast.vault import VaultError
from fullcast.vault.codes import Problem
from fullcast.vault.compose import FOLDERS, GENERATED_MARK, VOLUMES_FOLDER, borrowed, compose
from fullcast.vault.entities import Registry
from fullcast.vault.holdback import held_counts, hold_for, write_details
from fullcast.vault.merge import (
    NEEDS_MERGE,
    NONE,
    UNMERGED,
    Snapshot,
    merge_status,
    merged_table,
    snapshot_through,
)
from fullcast.vault.store import (
    MERGED_DIR,
    STATE_FILE,
    VaultBusy,
    VaultLock,
    handle_key,
    load_settings,
    private_dir,
    rel,
    require_vault,
    split_by_boundary,
    store_dir,
    view_dir,
    volume_dir,
)

MANIFEST = ".fullcast-view.json"
FORMAT = 1
EDITED_DIR = "edited"
_OWNER_DIR = ".obsidian"
_VOLUME = re.compile(r"vol[0-9]+")
_CHAPTER = re.compile(r"[0-9]+")
_SHA = re.compile(r"[0-9a-f]{64}")
_EDITED_NAME = 16  # hex characters of the hash that name a saved edited file


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _order(volume: str | None) -> int:
    return 0 if volume is None else spoilers.volume_number(volume) or 0


# --- the plan -------------------------------------------------------------------------------------


@dataclass
class ViewPlan:
    """The view to write, computed without writing anything."""

    files: dict[str, str]
    boundary: str | None
    through: str | None
    details: list[dict] = field(default_factory=list)
    waiting: list[str] = field(default_factory=list)
    sources: dict[str, dict[str, str]] = field(default_factory=dict)


def plan_view(project: Project) -> ViewPlan:
    """The files of the view, the hold's details, the volumes read that wait for their merge.

    The boundary applies first, to names: no volume past it is opened, except the merged
    copies the hold reads leniently."""
    require_vault(project)
    read = split_by_boundary(project, project.volumes())[0]
    statuses = {volume: merge_status(project, volume) for volume in read}
    counted = [volume for volume in read if statuses[volume] != NONE]
    waiting = [
        volume
        for volume in read
        if statuses[volume] in (UNMERGED, NEEDS_MERGE)
        or (statuses[volume] == NONE and merged_table(project, volume))
    ]
    if counted:
        snapshot = snapshot_through(project, counted[-1])
    else:
        snapshot = Snapshot(Registry(handle_key(project), get_language(project.language)))
    through = snapshot.volumes[-1] if snapshot.volumes else None
    sources: dict[str, dict[str, str]] = {}
    for volume in snapshot.volumes:
        table = merged_table(project, volume) or {}
        sources[volume] = {c: table[c] for c in sorted(table, key=lambda c: (int(c), c))}
    lent = borrowed(project, snapshot.volumes, summaries=load_settings(project).summaries)
    hold, details = hold_for(project, snapshot, lent)
    files = compose(snapshot, boundary=project.read_up_to, borrowed=lent, hold=hold)
    return ViewPlan(files, project.read_up_to, through, details, waiting, sources)


# --- the manifest ---------------------------------------------------------------------------------


def _safe_path(key: object) -> bool:
    """A relative path under ``vault/``: no drive, no root, no ``..``, forward slashes."""
    if not isinstance(key, str) or not key or "\\" in key or ":" in key:
        return False
    parts = PurePosixPath(key).parts
    return (
        not key.startswith("/")
        and bool(parts)
        and all(p not in ("", ".", "..") for p in parts)
        and parts[0] != _OWNER_DIR
        and key != MANIFEST
    )


def _valid(data: object) -> bool:
    if not isinstance(data, dict) or data.get("format") != FORMAT:
        return False
    for key in ("boundary", "through"):
        value = data.get(key)
        if value is not None and not (isinstance(value, str) and _VOLUME.fullmatch(value)):
            return False
    sources, files = data.get("sources"), data.get("files")
    if not isinstance(sources, dict) or not isinstance(files, dict):
        return False
    for volume, table in sources.items():
        if not _VOLUME.fullmatch(volume) or not isinstance(table, dict):
            return False
        if not all(_CHAPTER.fullmatch(c) and isinstance(h, str) for c, h in table.items()):
            return False
    return all(_safe_path(k) and isinstance(v, str) and _SHA.fullmatch(v) for k, v in files.items())


def read_manifest(project: Project) -> dict | None:
    """The manifest of the view in place; None when it is missing or damaged."""
    try:
        data = json.loads((view_dir(project) / MANIFEST).read_bytes().decode("utf-8"))
    except (OSError, UnicodeDecodeError, ValueError, RecursionError):
        return None
    return data if _valid(data) else None


def _manifest_text(plan: ViewPlan, files: dict[str, str]) -> str:
    data = {
        "format": FORMAT,
        "boundary": plan.boundary,
        "through": plan.through,
        "sources": plan.sources,
        "files": dict(sorted(files.items())),
    }
    return json.dumps(data, ensure_ascii=False, indent=2) + "\n"


# --- what the folder holds ------------------------------------------------------------------------


def _marked(path: Path) -> bool:
    """Whether the YAML header of a file bears ``GENERATED_MARK``."""
    try:
        text = path.read_bytes().decode("utf-8", errors="replace")
    except OSError:
        return False
    lines = text.split("\n")
    if not lines or lines[0].strip() != "---":
        return False
    for line in lines[1:]:
        if line.strip() == "---":
            return False
        if line.strip() == GENERATED_MARK:
            return True
    return False


def _generated(project: Project, manifest: dict | None) -> dict[str, str | None]:
    """The generated files in place: relative path -> hash written (None when unknown)."""
    folder = view_dir(project)
    if manifest is not None:
        return dict(manifest["files"])
    if not folder.is_dir():
        return {}
    found: dict[str, str | None] = {}
    for path in sorted(folder.rglob("*.md")):
        relative = path.relative_to(folder).as_posix()
        if path.is_file() and _safe_path(relative) and _marked(path):
            found[relative] = None
    return found


def _read(path: Path) -> bytes | None:
    try:
        return path.read_bytes()
    except OSError:
        return None


def _write_bytes(path: Path, data: bytes) -> None:
    """Write these bytes atomically (temp file in the same folder, then replace)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.parent / f"{path.name}.{secrets.token_hex(8)}.tmp"
    try:
        tmp.write_bytes(data)
        spoilers.replace_file(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


# --- writing --------------------------------------------------------------------------------------


@dataclass
class ViewReport:
    notes: int
    written: int
    removed: int
    edited_saved: int
    held_lines: int
    held_summaries: int
    through: str | None
    boundary: str | None
    kept_in_place: bool
    waiting: list[str]


def _receded(old: str | None, new: str | None) -> bool:
    """Whether the boundary moved back (no boundary is beyond every volume)."""
    if new is None:
        return False
    return old is None or _order(new) < _order(old)


def write_view(project: Project) -> ViewReport:
    """Write the view to ``vault/``: only generated files are written or removed."""
    require_vault(project)
    with VaultLock(project).held():
        plan = plan_view(project)
        held_lines = sum(1 for d in plan.details if "copy" in d)
        held_summaries = sum(1 for d in plan.details if "file" in d)

        def report(written: int, removed: int, saved: int, kept: bool) -> ViewReport:
            return ViewReport(
                len(plan.files), written, removed, saved, held_lines, held_summaries,
                plan.through, plan.boundary, kept, list(plan.waiting),
            )  # fmt: skip

        folder = view_dir(project)
        manifest = read_manifest(project)
        if (
            manifest is not None
            and plan.waiting
            and _order(plan.through) < _order(manifest["through"])
            and not _receded(manifest["boundary"], plan.boundary)
        ):
            return report(0, 0, 0, True)

        generated = _generated(project, manifest)
        ours = {path.casefold() for path in generated}
        for path in plan.files:
            if path.casefold() not in ours and (folder / path).exists():
                raise VaultError(
                    "{path}: a file of yours has the name of a note of the view; rename it",
                    volume=project.read_up_to, project=project, path=folder / path,
                )  # fmt: skip

        new = {path: text.encode("utf-8") for path, text in plan.files.items()}
        wanted = {path.casefold() for path in new}
        gone = [path for path in generated if path.casefold() not in wanted]

        # an edited generated file is saved before it is rewritten or removed; without a
        # manifest an edit cannot be told apart, so every marked file about to change is saved
        saved = 0
        for path, written_hash in generated.items():
            data = _read(folder / path)
            if data is None or (written_hash is not None and _sha(data) == written_hash):
                continue
            if path in new and new[path] == data:
                continue
            digest = _sha(data)
            _write_bytes(private_dir(project) / EDITED_DIR / f"{digest[:_EDITED_NAME]}.md", data)
            saved += 1

        # a run cut short leaves a manifest that knows every file it may have written
        interim: dict[str, str] = {}
        for path, known in generated.items():
            data = _read(folder / path)
            if known is not None or data is not None:
                interim[path] = known or _sha(data or b"")
        interim.update({path: _sha(data) for path, data in new.items()})
        spoilers.atomic_write_text(folder / MANIFEST, _manifest_text(plan, interim))

        written = 0
        for path, data in new.items():
            if _read(folder / path) != data:
                _write_bytes(folder / path, data)
                written += 1
        removed = 0
        for path in gone:
            target = folder / path
            if target.is_file():
                target.unlink()
                removed += 1
        for name in (*FOLDERS.values(), VOLUMES_FOLDER):
            sub = folder / name
            if sub.is_dir() and not any(sub.iterdir()):
                sub.rmdir()

        write_details(project, plan.details)
        final = {path: _sha(data) for path, data in new.items()}
        spoilers.atomic_write_text(folder / MANIFEST, _manifest_text(plan, final))
        return report(written, removed, saved, False)


# --- the checks of the view -----------------------------------------------------------------------

VIEW_PATH = "vault"


def _merge_marks(project: Project) -> dict[str, tuple[int, int]]:
    """Path -> (size, date) of every ``merged.json`` and merged copy: a merge changes them."""
    store = store_dir(project)
    marks: dict[str, tuple[int, int]] = {}
    for path in (*store.glob(f"*/{STATE_FILE}"), *store.glob(f"*/{MERGED_DIR}/*")):
        try:
            found = path.stat()
        except OSError:
            continue
        marks[path.as_posix()] = (found.st_size, found.st_mtime_ns)
    return marks


def checked_view(project: Project, *, write_held: bool = False) -> ViewPlan | None:
    """The plan of the view, for ``status`` and ``check``; None, writing nothing, when a merge
    or a writing of the view holds the lock, or ran while the plan was computed.

    The plan is computed without the lock (a merge does not wait for it); the lock is then
    tried once, only to conclude."""
    before = _merge_marks(project)
    plan = plan_view(project)
    with contextlib.ExitStack() as stack:
        try:
            stack.enter_context(VaultLock(project).held(wait=0.0))
        except VaultBusy:
            return None
        if _merge_marks(project) != before:
            return None
        if write_held:
            write_details(project, plan.details)
        return plan


def _extra(project: Project, plan: ViewPlan, manifest: dict | None) -> list[str]:
    """The generated files in place that the plan does not write."""
    wanted = {path.casefold() for path in plan.files}
    return [p for p in _generated(project, manifest) if p.casefold() not in wanted]


def view_state(project: Project, plan: ViewPlan) -> str:
    """``none`` (no view), ``fresh`` (the view is what ``plan`` would write) or ``stale``."""
    manifest = read_manifest(project)
    generated = _generated(project, manifest)
    if manifest is None and not generated:
        return "none"
    if (
        manifest is None
        or manifest["boundary"] != plan.boundary
        or manifest["sources"] != plan.sources
        or set(generated) != set(plan.files)
    ):
        return "stale"
    folder = view_dir(project)
    for path, text in plan.files.items():
        if _read(folder / path) != text.encode("utf-8"):
            return "stale"
    return "fresh"


def view_problems(project: Project, plan: ViewPlan) -> list[Problem]:
    """``store_opened``, ``view_ahead``, ``view_stale`` and ``view_held``, from this plan."""
    problems: list[Problem] = []
    for folder in (store_dir(project), project.root):
        if (folder / _OWNER_DIR).exists():
            problems.append(Problem(rel(project, folder / _OWNER_DIR), 0, "store_opened"))
    manifest = read_manifest(project)
    extra = _extra(project, plan, manifest)
    receded = manifest is not None and _receded(manifest["boundary"], plan.boundary)
    kept = (
        manifest is not None
        and bool(plan.waiting)
        and _order(plan.through) < _order(manifest["through"])
        and not receded
    )
    if receded or (extra and not kept):
        problems.append(Problem(VIEW_PATH, 0, "view_ahead", count=len(extra)))
    if view_state(project, plan) == "stale":
        problems.append(Problem(VIEW_PATH, 0, "view_stale"))
    for volume, count in sorted(held_counts(plan.details).items(), key=lambda i: _order(i[0])):
        path = rel(project, volume_dir(project, volume))
        problems.append(Problem(path, 0, "view_held", count=count))
    return problems
