"""The store on disk: its folders and files, its settings, handles, lock and re-check queue.

``vault-store/`` is durable, like ``annotations/``: chapter extracts, their merged copies, the
state of each merge, the settings, the salt of the handles and the re-check queue. No file or
folder name in it comes from the work. ``vault/`` is the reading view and nothing else: the
folder the owner opens in Obsidian. What is served to agents goes to ``build/private/vault/``.
"""

from __future__ import annotations

import contextlib
import dataclasses
import hashlib
import os
import re
import secrets
import sys
import time
import tomllib
import unicodedata
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import IO, Any

from fullcast import spoilers
from fullcast.project import Project
from fullcast.vault import VaultError

STORE_DIR = "vault-store"
VIEW_DIR = "vault"
SETTINGS_FILE = "vault.toml"
KEY_FILE = "handles.key"
RECHECK_FILE = "recheck.tsv"
MERGED_DIR = "merged"
STATE_FILE = "merged.json"

_LOCK_POLL = 0.05
_SALT_BYTES = 16
_RECHECK_ROW = re.compile(r"(vol[0-9]+)\t([0-9]+)\t(vol[0-9]+)")
_SAFE_PART = re.compile(r"[A-Za-z0-9_.-]+")

# -- paths ---------------------------------------------------------------------------------------


def store_dir(project: Project) -> Path:
    return project.root / STORE_DIR


def view_dir(project: Project) -> Path:
    return project.root / VIEW_DIR


def private_dir(project: Project) -> Path:
    return project.private_dir / "vault"


def volume_dir(project: Project, volume: str) -> Path:
    return store_dir(project) / volume


def extract_path(project: Project, volume: str, chapter: str) -> Path:
    return volume_dir(project, volume) / f"{chapter}.md"


def merged_path(project: Project, volume: str, chapter: str) -> Path:
    return volume_dir(project, volume) / MERGED_DIR / f"{chapter}.md"


def state_path(project: Project, volume: str) -> Path:
    return volume_dir(project, volume) / STATE_FILE


def lock_path(project: Project) -> Path:
    return project.build_dir / "vault" / "lock"


def rel(project: Project, path: Path) -> str:
    """``path`` from the root of the work, with forward slashes."""
    return spoilers.public_path(project, path)


# -- creation ------------------------------------------------------------------------------------


def has_vault(project: Project) -> bool:
    """Whether a vault exists: ``vault-store/vault.toml`` is there."""
    return (store_dir(project) / SETTINGS_FILE).is_file()


def require_vault(project: Project) -> None:
    if not has_vault(project):
        raise VaultError(
            "{path}: no vault in this work; run fullcast vault init first",
            project=project, path=store_dir(project) / SETTINGS_FILE,
        )  # fmt: skip


@dataclass(frozen=True)
class Settings:
    """``vault-store/vault.toml``; every key is optional."""

    max_chars: int = 12000
    reviewer_max_chars: int = 20000
    status_lines: int = 3
    identity_lines: int = 2
    speech_lines: int = 3
    relation_lines: int = 2
    recent_lines: int = 8
    not_included_max: int = 60
    reviewer_fact_lines: int = 3
    summaries: bool = True
    catch_up_max_characters: int = 150000


# table -> {key in the file: field of Settings}
_TABLES: dict[str, dict[str, str]] = {
    "context": {
        name: name
        for name in (
            "max_chars",
            "reviewer_max_chars",
            "status_lines",
            "identity_lines",
            "speech_lines",
            "relation_lines",
            "recent_lines",
            "not_included_max",
            "reviewer_fact_lines",
        )
    },
    "view": {"summaries": "summaries"},
    "catch_up": {"max_characters": "catch_up_max_characters"},
}

_SETTINGS_HEAD = """\
# fullcast vault settings. Every key is optional: a line left commented keeps its default.
# Unknown tables and keys are an error.
"""
_SETTINGS_NOTES = {
    "context": "# The context pack an agent reads before a chapter: its size, and lines per kind.",
    "view": "# The reading view: true, a volume's note takes up the story of the summaries.",
    "catch_up": "# Catch-up of volumes annotated before the vault: characters read per agent.",
}


def _toml_value(value: object) -> str:
    return ("true" if value else "false") if isinstance(value, bool) else str(value)


def _settings_text() -> str:
    defaults = Settings()
    blocks = [_SETTINGS_HEAD]
    for table, keys in _TABLES.items():
        lines = [_SETTINGS_NOTES[table], f"# [{table}]"]
        lines += [f"# {key} = {_toml_value(getattr(defaults, f))}" for key, f in keys.items()]
        blocks.append("\n".join(lines) + "\n")
    return "\n".join(blocks)


def init_store(project: Project) -> bool:
    """Create ``vault-store/``; False, touching nothing, if a vault already exists.

    An existing salt or re-check queue is never rewritten; ``vault.toml`` comes last, so a run
    cut short is simply run again.
    """
    if has_vault(project):
        return False
    folder = store_dir(project)
    folder.mkdir(parents=True, exist_ok=True)
    key = folder / KEY_FILE
    if not key.exists():
        spoilers.atomic_write_text(key, secrets.token_hex(_SALT_BYTES) + "\n")
    recheck = folder / RECHECK_FILE
    if not recheck.exists():
        spoilers.atomic_write_text(recheck, "")
    spoilers.atomic_write_text(folder / SETTINGS_FILE, _settings_text())
    return True


# -- settings ------------------------------------------------------------------------------------


def _settings_error(project: Project, message: str, path: Path, details: str | None = None):
    return VaultError(message, details, project=project, path=path)


def load_settings(project: Project) -> Settings:
    """The settings of ``vault.toml`` (defaults when it is absent)."""
    path = store_dir(project) / SETTINGS_FILE
    try:
        text = path.read_text(encoding="utf-8-sig")
    except FileNotFoundError:
        return Settings()
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError:
        raise _settings_error(project, "{path}: not valid TOML", path) from None
    values: dict[str, Any] = {}
    for table, content in data.items():
        if table not in _TABLES:
            raise _settings_error(project, "{path}: unknown table or key", path, table)
        if not isinstance(content, dict):
            raise _settings_error(project, "{path}: expected a table", path, table)
        for key, value in content.items():
            field = _TABLES[table].get(key)
            if field is None:
                raise _settings_error(
                    project, "{path}: unknown key in a table", path, f"[{table}] {key}"
                )
            wanted = type(getattr(Settings(), field))
            if type(value) is not wanted:  # a boolean is not a number, nor a number a boolean
                raise _settings_error(
                    project, "{path}: a value of the wrong type", path, f"[{table}] {key}"
                )
            values[field] = value
    return dataclasses.replace(Settings(), **values)


# -- handles -------------------------------------------------------------------------------------


def handle_key(project: Project) -> bytes:
    """The salt of the handles (``vault-store/handles.key``)."""
    path = store_dir(project) / KEY_FILE
    try:
        salt = bytes.fromhex(path.read_text(encoding="utf-8").strip())
    except FileNotFoundError:
        raise VaultError(
            "{path}: no salt for the handles; run fullcast vault init first",
            project=project, path=path,
        ) from None  # fmt: skip
    except (ValueError, UnicodeDecodeError):
        salt = b""
    if len(salt) != _SALT_BYTES:  # empty or cut short: handles could be computed from names
        raise VaultError(
            "{path}: not a hexadecimal salt of {length} characters",
            project=project, path=path, length=2 * _SALT_BYTES,
        )  # fmt: skip
    return salt


def make_handle(key: bytes, type: str, first_name: str, length: int = 8) -> str:
    """The first ``length`` hex characters of SHA-256 over the salt, the type and the name (NFC)."""
    digest = hashlib.sha256()
    for part in (key, type.encode("utf-8"), unicodedata.normalize("NFC", first_name).encode()):
        digest.update(len(part).to_bytes(4, "big"))
        digest.update(part)
    return digest.hexdigest()[:length]


# -- the lock ------------------------------------------------------------------------------------


def _try_lock(handle: IO[Any]) -> bool:
    try:
        if sys.platform == "win32":
            import msvcrt

            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        return False
    return True


def _unlock(handle: IO[Any]) -> None:
    try:
        if sys.platform == "win32":
            import msvcrt

            msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)  # same byte: never moved
        else:
            import fcntl

            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
    except OSError:
        pass


class VaultBusy(VaultError):
    """The lock is held by another run and the wait ran out: the vault is busy."""


class VaultLock:
    """``build/vault/lock``: one writer of the vault at a time (``merge``, ``view``).

    An operating-system lock on the file's first byte (``msvcrt.locking`` on Windows, ``flock``
    elsewhere), dropped by the system when the process ends, however it ends. The file is never
    written nor removed. Readers take no lock.
    """

    def __init__(self, project: Project) -> None:
        self.project = project
        self.path = lock_path(project)

    @contextlib.contextmanager
    def held(self, wait: float = 30.0) -> Iterator[None]:
        """Hold the lock; wait up to ``wait`` seconds for it, then refuse."""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        flags = os.O_RDWR | os.O_CREAT | getattr(os, "O_BINARY", 0)
        handle = os.fdopen(os.open(self.path, flags), "r+b", buffering=0)
        try:
            deadline = time.monotonic() + wait
            while not _try_lock(handle):
                if time.monotonic() >= deadline:
                    raise VaultBusy(
                        "{path}: a merge of the vault is in progress; run the command again "
                        "when it ends",
                        project=self.project, path=self.path,
                    )  # fmt: skip
                time.sleep(_LOCK_POLL)
            try:
                yield
            finally:
                _unlock(handle)
        finally:
            handle.close()


# -- the re-check queue --------------------------------------------------------------------------


@dataclass(frozen=True)
class RecheckRow:
    """A line of ``recheck.tsv``: an extract to check again against its text, and who asks."""

    volume: str
    chapter: str
    requested_by: str
    line: int


def read_recheck(project: Project) -> tuple[list[RecheckRow], list[int]]:
    """The valid rows of ``recheck.tsv``, and the numbers of the lines that hold anything else.

    A valid row is three tab-separated columns: a volume, a chapter number, a volume. Empty
    lines are skipped; an absent file is an empty queue.
    """
    path = store_dir(project) / RECHECK_FILE
    try:
        text = path.read_text(encoding="utf-8-sig")
    except FileNotFoundError:
        return [], []
    except UnicodeDecodeError:
        raise VaultError("{path}: not UTF-8 text", project=project, path=path) from None
    rows: list[RecheckRow] = []
    bad: list[int] = []
    for number, line in enumerate(text.splitlines(), start=1):
        if not line:
            continue
        match = _RECHECK_ROW.fullmatch(line)
        if match:
            rows.append(RecheckRow(*match.groups(), line=number))
        else:
            bad.append(number)
    return rows, bad


# -- private files and the boundary --------------------------------------------------------------


def write_private(project: Project, name: str, text: str) -> Path:
    """Write ``text`` atomically to ``build/private/vault/<name>``; return the path.

    ``name`` is written in code (``/`` separates folders), never taken from the work.
    """
    parts = PurePosixPath(name).parts
    if not parts or any(not _SAFE_PART.fullmatch(p) or p in (".", "..") for p in parts):
        raise ValueError(f"not a plain file name: {name!r}")
    path = private_dir(project).joinpath(*parts)
    spoilers.atomic_write_text(path, text)
    return path


def split_by_boundary(project: Project, volumes: Sequence[str]) -> tuple[list[str], list[str]]:
    """The volumes read (up to ``read_up_to``) and those beyond; a name that does not compare
    is beyond, with or without a boundary."""
    read: list[str] = []
    beyond: list[str] = []
    for volume in volumes:
        if spoilers.volume_number(volume) is None or project.is_restricted(volume):
            beyond.append(volume)
        else:
            read.append(volume)
    return read, beyond
