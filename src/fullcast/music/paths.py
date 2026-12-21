"""Where the music files of a work live, and the error every music module raises.

``music/`` holds text only (settings, catalogue, sheets, plans: versioned like
``annotations/``); ``build/music/`` holds what the tool can make again. Every function takes
the project and returns an absolute path; ``volume`` is a volume name (``vol03``), ``chapter``
a chapter number (``07``), ``track`` a track id (``t0012``).
"""

from __future__ import annotations

import os
from pathlib import Path

from fullcast.project import Project
from fullcast.spoilers import FullcastError

MUSIC_DIR = Path("music")
BUILD_DIR = Path("build") / "music"


class MusicError(FullcastError):
    """A refused music file or command. ``problems`` names each fault; they are details:
    shown for a volume the owner has read, written to ``build/private/`` otherwise."""

    def __init__(
        self,
        message: str,
        /,
        problems: list[str] | tuple[str, ...] = (),
        *,
        volume: str | None = None,
        project: Project | None = None,
        **params: int | float | os.PathLike[str],
    ) -> None:
        self.problems = list(problems)
        details = {f"problem {i}": p for i, p in enumerate(self.problems, 1)} or None
        super().__init__(message, details, volume=volume, project=project, **params)


def music_dir(project: Project) -> Path:
    return project.root / MUSIC_DIR


def settings_path(project: Project) -> Path:
    return music_dir(project) / "music.toml"


def has_music(project: Project) -> bool:
    """Whether ``fullcast music init`` was run: the settings file exists."""
    return settings_path(project).is_file()


def require_music(project: Project) -> None:
    """Refuse a project where ``fullcast music init`` was not run: the one message for it."""
    if not has_music(project):
        raise MusicError(
            "{path}: no music folder; run fullcast music init first",
            project=project, path=music_dir(project),
        )  # fmt: skip


def library_path(project: Project) -> Path:
    return music_dir(project) / "library.json"


def lock_path(project: Project) -> Path:
    return music_dir(project) / ".lock"


def sheet_path(project: Project, track: str) -> Path:
    return music_dir(project) / "sheets" / f"{track}.json"


def analysis_path(project: Project, track: str) -> Path:
    return music_dir(project) / "analysis" / f"{track}.json"


def registry_path(project: Project) -> Path:
    return music_dir(project) / "transitions.json"


def pins_path(project: Project) -> Path:
    return music_dir(project) / "pins.json"


def plan_path(project: Project, volume: str, chapter: str) -> Path:
    return music_dir(project) / "plans" / volume / f"{chapter}.json"


def bookends_path(project: Project) -> Path:
    return music_dir(project) / "bookends.toml"


def bookends_plan_path(project: Project, volume: str) -> Path:
    return music_dir(project) / "plans" / volume / "bookends.json"


def bookends_written_path(project: Project, volume: str) -> Path:
    """The digests of the bookend files the command wrote: never a plan, never under ``build/``."""
    return music_dir(project) / "plans" / volume / "bookends.written.json"


def decoded_path(project: Project, track: str) -> Path:
    return project.root / BUILD_DIR / "decoded" / f"{track}.flac"


def sources_dir(project: Project) -> Path:
    return project.root / BUILD_DIR / "sources"


def listen_dir(project: Project) -> Path:
    return project.root / BUILD_DIR / "listen"


def relisten_dir(project: Project, volume: str, chapter: str) -> Path:
    return project.root / BUILD_DIR / "relisten" / volume / chapter


def mix_path(project: Project, volume: str, chapter: str) -> Path:
    return project.root / "build" / "chapters" / volume / f"{chapter}.mix.flac"


def mix_info_path(project: Project, volume: str, chapter: str) -> Path:
    return project.root / "build" / "chapters" / volume / f"{chapter}.mix.json"


def private_dir(project: Project, volume: str) -> Path:
    return project.root / "build" / "private" / "music" / volume


def build_analysis_path(project: Project, track: str) -> Path:
    """Where the worker writes a track's analysis, before the host reads it and copies it to
    ``music/analysis/``."""
    return project.root / BUILD_DIR / "analysis" / f"{track}.json"


def beats_path(project: Project, track: str) -> Path:
    """The beats and downbeats the beats model gave for a track (``music_beats``)."""
    return project.root / BUILD_DIR / "beats" / f"{track}.json"


def structure_path(project: Project, track: str) -> Path:
    """What the structure model gave for a track (``music_structure``)."""
    return project.root / BUILD_DIR / "structure" / f"{track}.json"


def relative(project: Project, path: Path) -> str:
    """``path`` relative to the project root, POSIX style (``music/music.toml``)."""
    return Path(path).relative_to(project.root).as_posix()
