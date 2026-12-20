"""Spoiler boundary: nothing past ``read_up_to`` may reach any visible output.

Everything the user can see (console, ``status.json``, ``events.jsonl``, error messages,
tracebacks) must go through this module for volumes after the boundary. Visible text is a
*template* (written in code) plus numbers and paths; anything derived from the work goes in
``details``, which is written to ``build/private/`` instead of being shown.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import secrets
import string
import time
from collections.abc import Mapping
from pathlib import Path, PurePath, PurePosixPath
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from fullcast.project import Project

_VOLUME_RE = re.compile(r"vol(\d+)")
_SAFE_FILE_RE = re.compile(r"[A-Za-z0-9_.-]+")
_LABEL_RE = re.compile(r"[a-z0-9][a-z0-9_.:-]{0,47}")
_MIN_LEAK_LENGTH = 4


def volume_number(volume: str) -> int | None:
    """Return the number of a volume named ``vol01``, ``vol14``..., or None."""
    match = _VOLUME_RE.fullmatch(volume)
    return int(match.group(1)) if match else None


def is_restricted(read_up_to: str | None, volume: str) -> bool:
    """Whether ``volume`` lies past the boundary. Anything not comparable is restricted."""
    if read_up_to is None:
        return False
    boundary = volume_number(read_up_to)
    number = volume_number(volume)
    if boundary is None or number is None:
        return True
    return number > boundary


def is_hidden(project: Project, volume: str | None) -> bool:
    """Whether story-derived details about ``volume`` must stay out of sight.

    Fails closed: with a boundary set, output not tied to any volume is hidden too.
    """
    if project.read_up_to is None:
        return False
    return volume is None or is_restricted(project.read_up_to, volume)


class Label(str):
    """A short lowercase token written in code (step name, event kind), never story text.

    The only free-form strings allowed in visible output for restricted volumes. Wrapping a
    variable in ``Label`` is a deliberate act; a bare ``str`` is refused.
    """

    def __new__(cls, value: str) -> Label:
        return super().__new__(cls, check_label(value))


def is_label(value: object) -> bool:
    return isinstance(value, str) and _LABEL_RE.fullmatch(value) is not None


def check_label(value: object, what: str = "label") -> str:
    if not isinstance(value, str) or not _LABEL_RE.fullmatch(value):
        raise ValueError(f"{what} must match {_LABEL_RE.pattern!r}")
    return str(value)


def public_path(project: Project, path: PurePath) -> str:
    """Render a path for output: relative (POSIX style) when inside the project.

    The path is shown as is. For a restricted volume, never build a file or folder name
    from story text (chapter titles, lines, character names): the name itself would leak.
    """
    candidate = Path(path)
    if candidate.is_absolute():
        try:
            return candidate.relative_to(project.root).as_posix()
        except ValueError:
            return str(candidate)
    return candidate.as_posix()


def check_numeric_or_path(name: str, value: object) -> None:
    if isinstance(value, bool | int | PurePath):
        return
    if isinstance(value, float) and math.isfinite(value):
        return
    raise TypeError(
        f"parameter {name!r} must be a number or a path, not {type(value).__name__}: "
        "text from the work may only be passed through `details`"
    )


def format_message(project: Project | None, message: str, params: Mapping[str, Any]) -> str:
    """Fill a template with numbers and paths only; template and parameters must match."""
    fields = []
    for _, field, _, _ in string.Formatter().parse(message):
        if field is None:
            continue
        if not field.isidentifier():
            raise ValueError(f"template field {field!r} must be a plain name")
        fields.append(field)
    if set(fields) != set(params):
        raise ValueError(
            f"template fields {sorted(set(fields))} do not match parameters {sorted(params)}"
        )
    rendered: dict[str, object] = {}
    for name, value in params.items():
        check_numeric_or_path(name, value)
        if isinstance(value, PurePath):
            rendered[name] = public_path(project, value) if project else Path(value).as_posix()
        else:
            rendered[name] = value
    return message.format(**rendered)


def normalise_details(project: Project, value: Any) -> Any:
    """Turn paths inside details into project-relative text; the rest is kept."""
    if isinstance(value, PurePath):
        return public_path(project, value)
    if isinstance(value, Mapping):
        return {str(k): normalise_details(project, v) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [normalise_details(project, v) for v in value]
    return value


def _strings(value: Any) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, Mapping):
        return [s for item in value.values() for s in _strings(item)]
    if isinstance(value, list | tuple):
        return [s for item in value for s in _strings(item)]
    return []


def replace_file(source: Path, target: Path, *, attempts: int = 10) -> None:
    """``os.replace``, tried again for a moment while Windows refuses it because another
    process holds ``target`` open (a reader such as the review page; about 1 s in all)."""
    for attempt in range(attempts):
        try:
            os.replace(source, target)
            return
        except PermissionError:
            if attempt == attempts - 1:
                raise
            time.sleep(0.02 * (attempt + 1))


def atomic_write_text(path: Path, text: str) -> None:
    """Write ``path`` atomically (unique temp file in the same folder, then replace).

    Retries briefly on Windows sharing violations; leaves no temp file behind on failure.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    # Not mkstemp, which gives 0600: created with 0666, the umask applies as for any file.
    tmp = path.parent / f"{path.name}.{secrets.token_hex(8)}.tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o666)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as handle:
            handle.write(text)
        replace_file(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def write_private_at(root: Path, volume: str | None, payload: Mapping[str, Any]) -> str:
    """Write ``payload`` under ``<root>/build/private/``; return the root-relative path."""
    stem = volume if volume and _SAFE_FILE_RE.fullmatch(volume) and ".." not in volume else "misc"
    body = json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True, default=str)
    digest = hashlib.sha256(body.encode("utf-8")).hexdigest()[:12]
    relative = PurePosixPath("build", "private", f"{stem}-{digest}.json")
    atomic_write_text(root.joinpath(*relative.parts), body + "\n")
    return relative.as_posix()


def write_private(project: Project, volume: str | None, payload: Mapping[str, Any]) -> str:
    """Write ``payload`` under ``build/private/``; return its project-relative path."""
    return write_private_at(project.root, volume, normalise_details(project, payload))


def redact(
    project: Project,
    volume: str | None,
    message: str,
    /,
    details: Mapping[str, Any] | str | None = None,
    **params: int | float | PurePath,
) -> str:
    """Return text that is safe to show for ``volume``.

    ``message`` is a template written in code; ``params`` fill it and may only be numbers or
    paths. ``details`` is anything derived from the work: shown after the message for volumes
    up to ``read_up_to``, otherwise written to ``build/private/`` and replaced by its path.
    ``volume=None`` means the output is not about a volume: details are then hidden whenever
    a boundary is set (fail closed).

    Paths (in ``params`` or ``details``) are shown as is, relative to the project. For a
    restricted volume, never name a file or folder from story text (chapter titles, lines,
    character names): the name itself would leak.
    """
    details = normalise_details(project, details)
    for text in _strings(details):
        if len(text) >= _MIN_LEAK_LENGTH and text in message:
            raise ValueError("details text must not also appear in the message")
    text = format_message(project, message, params)
    if details is None or details == "" or details == {}:
        return text
    if is_hidden(project, volume):
        where = write_private(project, volume, {"message": text, "details": details})
        return f"{text} [details: {where}]"
    if isinstance(details, Mapping):
        lines = "\n".join(f"  {key}: {value}" for key, value in details.items())
    else:
        lines = f"  {details}"
    return f"{text}\n{lines}"


class FullcastError(Exception):
    """An error whose text is safe by construction.

    ``str(error)`` and tracebacks carry only the template filled with numbers and paths.
    ``details`` (anything from the work) stays on the object and is shown, or hidden in
    ``build/private/``, only by ``render()``.
    """

    def __init__(
        self,
        message: str,
        /,
        details: Mapping[str, Any] | str | None = None,
        *,
        volume: str | None = None,
        project: Project | None = None,
        **params: int | float | PurePath,
    ) -> None:
        self.template = message
        self.params = dict(params)
        self.details = details
        self.volume = volume
        self.project = project
        super().__init__(format_message(project, message, params))

    def render(self) -> str:
        """Text for the console. Fails closed: no project to judge the volume, no details."""
        if self.project is None:
            return str(self)
        return redact(self.project, self.volume, self.template, self.details, **self.params)
