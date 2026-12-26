"""The rendering job of a chapter: its plan resolved, everything the worker will read.

The worker never opens a file of ``music/``, nor a timeline, nor compares a date: the host
reads the chapter's voice and its timeline (a pair checked here, size and time), the plan,
the catalogue and the settings, and gives the worker the voice's takes already at 48 kHz.
Every path is POSIX and relative to the project root, never outside it.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import asdict
from typing import Any

from fullcast.music import paths
from fullcast.music.library import Library, load_library
from fullcast.music.paths import MusicError
from fullcast.music.placing import BOOKEND_KINDS, RATE, voice_of, voice_to_job
from fullcast.music.plans import Cue, load_plan
from fullcast.music.registry import Registry, Transition, current, load_registry
from fullcast.music.settings import load_settings
from fullcast.music.sheets import load_sheet
from fullcast.project import Project

FORMAT = 1
PLACING_KEYS = ("anchor_tolerance_s", "min_gap_s", "relaunch_pause_s", "intro_max_s",
                "outro_max_s")  # fmt: skip


def _leg(cue: Cue, ids: Mapping[str, str]) -> dict[str, Any]:
    """One cue as a leg; ``ids`` gives the entry each transition id cited is played as."""
    end = cue.end

    def played(ident: str | None) -> str | None:
        return None if ident is None or ident == "start" else ids.get(ident, ident)

    ending = {"how": end.how, "transition": played(end.transition), "fade_s": end.fade_s,
              "shape": end.shape}  # fmt: skip
    if end.until_s is not None:  # absent otherwise: a mix already made stays up to date
        ending["until_s"] = end.until_s
    return {
        "cue": cue.id, "track": cue.track, "enter": played(cue.enter),
        "path": [played(p) for p in cue.path], "gain_db": cue.gain_db,
        "end": ending,
    }  # fmt: skip


def chain_of(cues: Sequence[Cue], ids: Mapping[str, str] | None = None) -> dict[str, Any]:
    """Cues joined by crossings as one chain: placed by its first cue (``at``, ``anchor``,
    ``lead_in_s``, ``relay``), each cue a leg. ``ids`` maps a transition id cited to the
    entry it is played as (``registry.current``)."""
    first = cues[0]
    return {
        "at": None if first.at is None else {"segment": first.at.segment, "edge": first.at.edge},
        "anchor": None if first.anchor is None else {"track_s": first.anchor.track_s,
                                                      "pass": first.anchor.pass_},  # fmt: skip
        "lead_in_s": first.lead_in_s or 0.0,
        "relay": first.relay,
        "legs": [_leg(cue, ids or {}) for cue in cues],
    }  # fmt: skip


def grouped(cues: Sequence[Cue]) -> list[list[int]]:
    """The indexes of the cues of each chain, in order: a cue that follows one ending by a
    ``cross`` is a leg of its chain (whether it enters by that crossing is the check's)."""
    found: list[list[int]] = []
    for index in range(len(cues)):
        if found and cues[index - 1].end.how == "cross":
            found[-1].append(index)
        else:
            found.append([index])
    return found


def cited(cue: Cue) -> list[str]:
    """The transition ids a cue cites, in its order: its entry, its path, its end."""
    found = [] if cue.enter == "start" else [cue.enter]
    found += list(cue.path)
    if cue.end.how in ("stop", "cross") and cue.end.transition:
        found.append(cue.end.transition)
    return found


def transition_of(entry: Transition) -> dict[str, Any]:
    """An entry of the register as a job carries it."""
    return {"kind": entry.kind, "track": entry.track, "to_track": entry.to_track,
            "from": entry.from_, "to": entry.to,
            "fade": {"samples": entry.fade.samples, "shape": entry.fade.shape}}  # fmt: skip


def proof_of(entry: Transition, library: Library) -> dict[str, Any] | None:
    """The sound heard of a kept entry, as the rendering compares a splice with it;
    ``decode_changed`` when a decoding in place is not one the sound was made from. None
    without a sound heard."""
    heard = entry.listen
    if heard is None:
        return None
    pcm = heard.get("pcm") or {}
    tracks = [entry.track] + ([entry.to_track] if entry.to_track else [])
    changed = False
    for track_id in tracks:
        decoded = library.get(track_id).decoded
        changed = changed or decoded is None or pcm.get(track_id) != decoded.pcm_sha256
    proof = {key: heard[key] for key in ("media", "pcm_sha256", "form", "splices", "before_s",
                                         "after_s")}  # fmt: skip
    return {**proof, "decode_changed": changed}


def played_as(registry: Registry, cues: Sequence[Cue]) -> dict[str, str]:
    """Each transition id the cues cite, and the entry it is played as (``current``: its
    hearing again kept at the same points, else itself). Ids not in the register are left
    out (the check names them)."""
    found = {}
    for cue in cues:
        for ident in cited(cue):
            try:
                found[ident] = current(registry, ident).id
            except MusicError:
                continue
    return found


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


def bookend_part(project: Project, volume: str, chapter: str) -> Mapping[str, Any] | None:
    """The opening or ending part of the bookends plan that ``chapter`` is; None otherwise."""
    from fullcast.music.bookends import parts_of

    found = [p for p in parts_of(project, volume, chapter) if p["kind"] in BOOKEND_KINDS]
    return found[0] if found else None


def _voice_job(project: Project, volume: str, chapter: str) -> dict[str, Any]:
    """The chapter's assembled voice as a job carries it; ``MusicError`` when it is not
    assembled, or its voice and timeline do not match."""
    from fullcast.assembly.chapter import AssemblyError, chapter_path, read_chapter

    audio = chapter_path(project.root, volume, chapter)
    try:
        timeline = read_chapter(audio, project)
    except AssemblyError as error:
        raise MusicError(error.template, volume=volume, project=project,
                         **error.params) from None  # fmt: skip
    voice = voice_of(timeline)
    return {
        "audio": paths.relative(project, audio), "size": timeline.audio_size,
        "rate": timeline.rate, "file_samples": timeline.samples, "samples": voice.samples,
        "takes": voice_to_job(voice),
    }  # fmt: skip


def _levels(project: Project) -> dict[str, Any]:
    levels = asdict(load_settings(project).levels)
    levels["levelling_db"] = list(levels["levelling_db"])
    return levels


def bookend_job(project: Project, volume: str, chapter: str,
                part: Mapping[str, Any]) -> dict:  # fmt: skip
    """The job of an opening or an ending (format 1): its voice, the one track of its part,
    played whole, and its passages without singing. The voice's loudness is the one all the
    volume's takes are brought to (``TAKE_LOUDNESS_LUFS``), so that the mix depends on no
    other chapter."""
    from fullcast.assembly.loudness import TAKE_LOUDNESS_LUFS

    paths.require_music(project)
    track = str(part["track"])
    tracks = tracks_of(project, load_library(project), [track])
    tracks[track]["sung"] = load_sheet(project, track).vocals == "sung"
    job = {
        "format": FORMAT, "kind": part["kind"], "volume": volume, "chapter": chapter,
        "voice": _voice_job(project, volume, chapter),
        "relisten": paths.relative(project, paths.relisten_dir(project, volume, chapter)),
        "levels": _levels(project), "voice_lufs": TAKE_LOUDNESS_LUFS, "tracks": tracks,
        "part": {"track": track, "vocal_free": [list(p) for p in part.get("vocal_free", [])]},
        "continue_from": None, "continue_gain_db": None,
    }  # fmt: skip
    if "together" in part:  # the lines of the credits never parted by the singing
        job["part"]["together"] = list(part["together"])
    if part["kind"] == "ending":  # the ending started early under the last chapter goes on
        from fullcast.music.mixes import ending_continuation

        found = ending_continuation(project, volume)
        if found is not None:
            job["continue_from"], job["continue_gain_db"] = found
    return job


def _ending_start(project: Project, volume: str, chapter: str) -> Mapping[str, Any] | None:
    """The ``ending_start`` part of the bookends plan that ``chapter`` carries; None otherwise."""
    from fullcast.music.bookends import parts_of

    found = [p for p in parts_of(project, volume, chapter) if p["kind"] == "ending_start"]
    return found[0] if found else None


def chapter_job(project: Project, volume: str, chapter: str) -> dict:
    """The job of rendering ``chapter`` of ``volume`` (format 1): an opening's or an ending's
    (``bookend_job``) when the chapter is one, else its plan's. ``MusicError`` when the
    chapter has no plan, is not assembled, or its voice and timeline do not match."""
    paths.require_music(project)
    part = bookend_part(project, volume, chapter)
    if part is not None:
        return bookend_job(project, volume, chapter, part)
    settings = load_settings(project)
    plan = load_plan(project, volume, chapter)
    early = _ending_start(project, volume, chapter)
    if plan is None and early is None:
        raise MusicError(
            "{path}: no plan for this chapter", volume=volume, project=project,
            path=paths.plan_path(project, volume, chapter),
        )  # fmt: skip
    cues = plan.cues if plan is not None else ()
    library = load_library(project)
    registry = load_registry(project)
    ids = played_as(registry, cues)
    transitions, proofs, unheard = {}, {}, []
    for ident in dict.fromkeys(ids.values()):
        entry = registry.get(ident)
        transitions[ident] = transition_of(entry)
        proof = proof_of(entry, library)
        if proof is not None:
            proofs[ident] = proof
        elif entry.state == "kept":  # an imported decision, kept without its sound: played as
            unheard.append(ident)  # it is; anything else without a proof, the worker refuses
    laid = [c.track for c in cues] + ([str(early["track"])] if early is not None else [])
    tracks = tracks_of(project, library, laid)
    for track_id, entry in tracks.items():  # a sung track gets song_gain_db in the mix
        entry["sung"] = load_sheet(project, track_id).vocals == "sung"
    placing = asdict(settings.placing)
    job = {
        "format": FORMAT, "kind": "chapter", "volume": volume, "chapter": chapter,
        "voice": _voice_job(project, volume, chapter),
        "relisten": paths.relative(project, paths.relisten_dir(project, volume, chapter)),
        "levels": _levels(project),
        "placing": {key: placing[key] for key in PLACING_KEYS},
        "tracks": tracks,
        "transitions": transitions, "proofs": proofs,
        "chains": [chain_of([cues[i] for i in chain], ids) for chain in grouped(cues)],
    }  # fmt: skip
    if unheard:  # the key only when there is one: every other job stays what it was
        job["unheard"] = sorted(unheard)
    # the ending's track starts under the last lines (skills/reference/music.md)
    if early is not None:
        job["ending_start"] = {"track": str(early["track"]),
                               "before_end_s": float(early["before_end_s"])}  # fmt: skip
    return job
