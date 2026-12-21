"""What the other parts of fullcast read of the media work (docs/media.md, "For other parts of
fullcast"). They call this module only: never the folders of ``build/media/`` directly, never
the video.

- ``sources``, ``episodes``: the sources and their episodes, with code, volume, dub group and
  the state of each step;
- ``audio``: the path of an episode's ``voice``, ``rest`` (the track without voice: two
  channels at 44 100 Hz) or ``mix``, whether it is current and which separator made it;
- ``is_readable``, ``is_admitted``, ``episode_volume``: the reading boundary of an episode;
- ``cues``, ``words``: the subtitle lines and the timed words of an episode, only for a volume
  the episode is admitted for (``MediaError`` of code ``episode_not_admitted`` otherwise);
- ``container_can_read``, ``passing_copy``: whether the engine can read a path, and a copy of
  a file under ``build/media/tmp/`` for as long as the work on it lasts.

Everything but ``cues`` and ``words`` gives numbers, codes, identifiers and paths only: it may
be called on a hidden episode. The session operations ``media_probe``, ``media_extract``,
``separate``, ``media_assemble`` and ``media_transcribe`` are methods of the worker session
(``fullcast.session``); ``separate`` takes ``separator=load_config(project).prepare.separator``.
"""

from __future__ import annotations

import json
import shutil
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from fullcast.media import boundary, files, paths
from fullcast.media.config import EpisodeRef, Source, load_config
from fullcast.media.errors import MediaError
from fullcast.media.state import FINISHED, STEPS, inputs_digest, is_current, read_state
from fullcast.media.subtitles import Cue, read_cues
from fullcast.quality.transcript import Word

if TYPE_CHECKING:
    from fullcast.project import Project

AUDIO_KINDS = ("voice", "rest", "mix")
TMP_DIR = "tmp"


@dataclass(frozen=True)
class EpisodeInfo:
    """An episode: ``steps`` maps each step of ``state.STEPS`` to its state ("" when not
    made); ``alerts`` are codes."""

    ref: EpisodeRef
    volume: str | None
    dub: str
    language: str
    steps: dict[str, str]
    alerts: tuple[str, ...]


@dataclass(frozen=True)
class AudioFile:
    """A track of an episode. ``current``: the steps that made it finished on the inputs the
    settings ask now (false after a change of separator, of ``separate_slice_seconds`` or of
    ``separate_overlap_seconds``, until the episode is prepared again); ``separator``: the one
    that made the track, empty for ``mix`` and for a voice that was not separated.

    ``current`` compares the digests kept in ``state.json``, starting from the one the
    extraction recorded: it does not see what only a new probe would (an episode file replaced
    in its folder, another choice of track by the selectors). ``media prepare`` sees both."""

    path: Path
    current: bool
    separator: str


def sources(project: Project) -> list[Source]:
    return list(load_config(project).sources)


def episodes(project: Project, source: str | None = None) -> list[EpisodeInfo]:
    config = load_config(project)
    chosen = [config.source(source)] if source is not None else list(config.sources)
    found = []
    for src in chosen:
        for episode in src.episodes:
            ref = EpisodeRef(src.name, episode.code)
            state = read_state(project, ref)
            found.append(
                EpisodeInfo(
                    ref=ref,
                    volume=episode.volume,
                    dub=src.dub,
                    language=src.language,
                    steps={name: state.step(name).state for name in STEPS},
                    alerts=state.alerts,
                )
            )
    return found


def episode_list(source: Source, text: str | None) -> list[str]:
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


def audio(project: Project, ref: EpisodeRef, kind: str) -> AudioFile | None:
    """``kind`` among ``voice``, ``rest``, ``mix``; None when its file is not there."""
    if kind not in AUDIO_KINDS:
        raise MediaError("a track of an episode is voice, rest or mix", {"kind": kind}, code="ref")
    config = load_config(project)
    source = config.source(ref.source)
    config.episode(ref)  # an unknown episode is an error, not an absent file
    path = {
        "voice": paths.voice_path,
        "rest": paths.rest_path,
        "mix": paths.mix_path,
    }[kind](project, ref)
    if not path.is_file():
        return None
    state = read_state(project, ref)

    def finished(step: str) -> bool:
        return state.step(step).state in FINISHED

    if kind == "mix":
        return AudioFile(path, finished("extract"), "")
    extracted = state.step("extract").inputs
    if not finished("extract") or not extracted:
        return AudioFile(path, False, state.separator if source.separate else "")
    # the digests media prepare computes (_Run._separate_inputs, _assemble_inputs)
    settings = config.prepare
    if source.separate:
        separated = inputs_digest("separate", extracted, settings.separator,
                                  settings.separate_slice_seconds,
                                  settings.separate_overlap_seconds)  # fmt: skip
        assembled = inputs_digest("assemble", separated, state.separation)
        current = is_current(state, "separate", separated) and is_current(
            state, "assemble", assembled
        )
        return AudioFile(path, current, state.separator)
    assembled = inputs_digest("assemble", extracted, "mono")
    current = is_current(state, "assemble", assembled) and state.step("separate").state == "skipped"
    return AudioFile(path, current, "")


def is_readable(project: Project, ref: EpisodeRef) -> bool:
    return boundary.is_readable(project, load_config(project), ref)


def is_admitted(project: Project, ref: EpisodeRef, volume: str | None) -> bool:
    """Whether the episode may serve work on ``volume`` (None: the common part)."""
    return boundary.is_admitted(project, load_config(project), ref, volume)


def episode_volume(project: Project, ref: EpisodeRef) -> str | None:
    return boundary.episode_volume(load_config(project), ref)


def _admitted_or_raise(project: Project, ref: EpisodeRef, volume: str | None) -> None:
    if not is_admitted(project, ref, volume):
        raise MediaError(
            "this episode is not admitted for the volume asked: its text stays hidden",
            {"episode": str(ref), "volume": volume or "common part"},
            code="episode_not_admitted",
        )


def cues(project: Project, ref: EpisodeRef, *, for_volume: str | None) -> list[Cue]:
    """The subtitle lines of the episode, for work on ``for_volume`` (None: the common part)."""
    _admitted_or_raise(project, ref, for_volume)
    return read_cues(project, ref)


def words(project: Project, ref: EpisodeRef, *, for_volume: str | None) -> list[Word]:
    """The words heard on ``voice.flac``, for work on ``for_volume`` (None: the common part);
    empty when the episode is not transcribed."""
    _admitted_or_raise(project, ref, for_volume)
    path = paths.words_path(project, ref)
    if not path.is_file():
        return []
    data = json.loads(path.read_text(encoding="utf-8"))
    return [
        Word(str(w["text"]), float(w["start"]), float(w["end"]), float(w["probability"]))
        for w in data.get("words", [])
    ]


def container_can_read(path: Path) -> bool:
    """Whether the engine's container can read ``path`` through a mount: false on a network
    path (then use ``passing_copy``)."""
    from fullcast.media.access import is_network_path  # access opens sessions: imported late

    return not is_network_path(path)


@contextmanager
def passing_copy(project: Project, path: Path, name: str) -> Iterator[Path]:
    """Copy ``path`` to ``build/media/tmp/<name><ext>`` and give that copy; it is removed on
    leaving, whatever happened."""
    target = project.build_dir / "media" / TMP_DIR / f"{name}{Path(path).suffix.lower()}"
    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        shutil.copyfile(path, target)
        yield target
    finally:
        target.unlink(missing_ok=True)
