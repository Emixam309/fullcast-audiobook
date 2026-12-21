"""The rendering job of a chapter: its plan resolved, everything the worker will read.

The worker never opens a file of ``music/``, nor a timeline, nor compares a date: the host
reads the chapter's voice and its timeline (a pair checked here, size and time), the plan,
the catalogue and the settings, and gives the worker the voice's takes already at 48 kHz.
Every path is POSIX and relative to the project root, never outside it.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import asdict
from typing import Any

from fullcast.music import paths
from fullcast.music.library import Library, load_library
from fullcast.music.paths import MusicError
from fullcast.music.placing import RATE, voice_of, voice_to_job
from fullcast.music.plans import Cue, load_plan
from fullcast.music.settings import load_settings
from fullcast.music.sheets import load_sheet
from fullcast.project import Project

FORMAT = 1
PLACING_KEYS = ("anchor_tolerance_s", "min_gap_s", "relaunch_pause_s", "intro_max_s",
                "outro_max_s")  # fmt: skip


def chain_of(cue: Cue) -> dict[str, Any]:
    """One cue as a chain of one leg (crossings join several: a later task)."""
    end = cue.end
    return {
        "at": None if cue.at is None else {"segment": cue.at.segment, "edge": cue.at.edge},
        "anchor": None if cue.anchor is None else {"track_s": cue.anchor.track_s,
                                                    "pass": cue.anchor.pass_},  # fmt: skip
        "lead_in_s": cue.lead_in_s or 0.0,
        "relay": cue.relay,
        "legs": [{
            "cue": cue.id, "track": cue.track,
            "enter": None if cue.enter == "start" else cue.enter, "path": list(cue.path),
            "gain_db": cue.gain_db,
            "end": {"how": end.how, "transition": end.transition, "fade_s": end.fade_s},
        }],
    }  # fmt: skip


def tracks_of(project: Project, library: Library, track_ids: Iterable[str]) -> dict[str, Any]:
    """The tracks a job reads: the decoding's place, identity and length; a track not decoded
    yet has its probed length, marked ``estimated``. ``MusicError`` for an unknown track or one
    whose length is not known at all."""
    found: dict[str, Any] = {}
    for track_id in dict.fromkeys(track_ids):
        track = library.get(track_id)
        entry: dict[str, Any] = {
            "decoded": paths.relative(project, paths.decoded_path(project, track_id)),
            "pcm_sha256": None, "samples": 0, "sung": False,
        }  # fmt: skip
        if track.decoded is not None:
            entry["pcm_sha256"] = track.decoded.pcm_sha256
            entry["samples"] = track.decoded.samples
        elif track.seconds is not None:
            entry["samples"] = round(track.seconds * RATE)
            entry["estimated"] = True
        else:
            raise MusicError(f"{track_id}: neither decoded nor probed; its length is not known")
        found[track_id] = entry
    return found


def chapter_job(project: Project, volume: str, chapter: str) -> dict:
    """The job of rendering ``chapter`` of ``volume`` (format 1). ``MusicError`` when the
    chapter has no plan, is not assembled, or its voice and timeline do not match."""
    from fullcast.assembly.chapter import AssemblyError, chapter_path, read_chapter

    paths.require_music(project)
    settings = load_settings(project)
    plan = load_plan(project, volume, chapter)
    if plan is None:
        raise MusicError(
            "{path}: no plan for this chapter", volume=volume, project=project,
            path=paths.plan_path(project, volume, chapter),
        )  # fmt: skip
    audio = chapter_path(project.root, volume, chapter)
    try:
        timeline = read_chapter(audio, project)
    except AssemblyError as error:
        raise MusicError(error.template, volume=volume, project=project,
                         **error.params) from None  # fmt: skip
    voice = voice_of(timeline)
    library = load_library(project)
    tracks = tracks_of(project, library, (c.track for c in plan.cues))
    for track_id, entry in tracks.items():  # a sung track gets song_gain_db in the mix
        entry["sung"] = load_sheet(project, track_id).vocals == "sung"
    levels = asdict(settings.levels)
    levels["levelling_db"] = list(levels["levelling_db"])
    placing = asdict(settings.placing)
    return {
        "format": FORMAT, "kind": "chapter", "volume": volume, "chapter": chapter,
        "voice": {
            "audio": paths.relative(project, audio), "size": timeline.audio_size,
            "rate": timeline.rate, "file_samples": timeline.samples, "samples": voice.samples,
            "takes": voice_to_job(voice),
        },
        "relisten": paths.relative(project, paths.relisten_dir(project, volume, chapter)),
        "levels": levels,
        "placing": {key: placing[key] for key in PLACING_KEYS},
        "tracks": tracks,
        "transitions": {}, "proofs": {},
        "chains": [chain_of(cue) for cue in plan.cues],
    }  # fmt: skip
