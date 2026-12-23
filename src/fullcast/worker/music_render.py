"""The ``music_render`` op: a chapter's job to its mix (no GPU).

Each item is a job (``fullcast.music.jobs``, its JSON text) that the host resolved entirely:
the voice and its takes, the decodings, the chains to lay, the levels. The worker reads the
voice and the decodings, builds each chain's music track (``music_geometry.music_track``),
places the chains (``placing.place``, the very code of the host's check), levels and mixes them
under the voice (``music_mix.mix_chapter``), then writes the mix at ``output`` (a provisional
name the host renames) and the excerpts to listen to again in the job's ``relisten`` folder.
It opens no file of ``music/`` and no timeline. An opening's or an ending's job
(``kind``) is cut into its takes at the job's bounds, each placed in the one track of the part
(``placing.place_lines``) and mixed over the track played whole (``music_mix.mix_bookend``);
an excerpt is written for each line (``NN-line``), and a warning ``line_on_song:<n>`` for each
line a passage without singing does not hold (on a sung track). A chapter's job may carry
``ending_start``: the ending's track is laid from ``placing.early_start`` to the end of the
voice, as a cue under the voice, and reported as an ``ending_start`` cue (``track_to``,
``end_gain_db``); without a start possible, the warning ``early_start_impossible``. An ending's
job with ``continue_from`` goes on from that sample of its track, from ``continue_gain_db``,
rising to its level over ``RISE``.

A job may take kept transitions (``transitions``, ``proofs``): what is validated is what is
rendered. Each splice laid is compared (``music_listen.compare_window``) to the sound the owner
listened to (``proofs``), on the window the route really plays around it, bounded by the
neighbouring splices and by the edges of both; a ``failed`` verdict names the transition in
``MusicRendered.refused`` and then nothing is written. Without the kept file the whole listening
sound is made again and its digest compared to the proof's (``same`` only). The sounds listened
to are read, never written. An excerpt is written for each transition taken (``NN-splice``).
A transition the job names in ``unheard`` (kept without a sound listened to: a decision imported
without it) carries no proof: nothing is compared for it, and it is played as it is.

Every path of the job, read or written, must lie under the project root
(``music_files.confined``). An item fails alone, and leaves nothing at ``output``:

- ``bad_request``: a job that cannot be read, of an unknown format, with a path outside the
  root, a written path outside its own folder (``output`` under ``build/chapters/``,
  ``relisten`` inside ``build/music/relisten/``, neither one on or around a path read), or
  one the rendering does not do (a track never decoded, a segment no take holds, an anchor
  the route does not reach, what is not rendered (``not_supported``: a transition the job
  does not carry with its proof), music past ``outro_max``: the rendering
  never fades by itself, a refusal of the mix maths);
- ``missing_file``: the voice or a decoding is not there;
- ``stale_input``: a decoding whose digest is no longer the job's, a voice whose size or
  number of samples is no longer the job's (or whose 48 kHz length disagrees with it by more
  than a resampler's rounding, ``ROUNDING``);
- ``failed``: anything else, writing included.

What comes back to the host never holds a free text: an error's message is a closed code,
with a track id where it says which track; a result holds ids, numbers, closed warning codes
and paths of the job.
"""

from __future__ import annotations

import contextlib
import dataclasses
import itertools
import json
import re
from collections.abc import Mapping
from pathlib import Path, PurePosixPath
from typing import Any

import numpy as np

from fullcast.assembly.chapter import CHAPTERS_DIR
from fullcast.music import paths, placing
from fullcast.music.jobs import FORMAT, PLACING_KEYS
from fullcast.worker import music_io
from fullcast.worker.music_files import OutsideRoot, confined, pcm_sha256
from fullcast.worker.music_geometry import (
    RenderInputError,
    music_track,
    placed_splices,
    splice_positions,
)
from fullcast.worker.music_listen import FORMS, compare_window, listen_sound
from fullcast.worker.music_mix import ChainAudio, CueGain, MixOut, mix_bookend, mix_chapter
from fullcast.worker.protocol import MusicRendered, RenderedCue

RATE = placing.RATE
ENTRY = (5 * RATE, 15 * RATE)  # an entry's excerpt: before and after the cue's start
SPLICE = (5 * RATE, 15 * RATE)  # a transition's excerpt: before and after the splice
END = (15 * RATE, 5 * RATE)  # an end's excerpt: before and after the cue's end
LINE = (5 * RATE, 15 * RATE)  # an opening's or an ending's line: before and after its start
EXCERPT = re.compile(r"\d+-[a-z_]+\.flac")  # the name of an excerpt this op writes
LEVEL_KEYS = ("under_voice_lu", "pause_lift_db", "pause_min_s", "song_gain_db")  # numbers
RELISTEN_DIR = paths.BUILD_DIR / "relisten"  # the excerpts' folder; a job's is one inside it
ROUNDING = 2  # the samples a resampler's rounding may add or leave out
RISE = RATE  # an ending that goes on from the last chapter reaches its level over this


class _Refused(Exception):
    """An item that fails: its protocol code and a closed message."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


class _Stopped(Exception):
    """The request was cancelled while an item was in progress."""


def music_render(ctx: Any, params: Any, *, io: Any = music_io) -> None:
    total = len(params.items)
    for done, item in enumerate(params.items):
        if ctx.cancelled:
            return
        ctx.progress(done, total)
        try:
            rendered = _render(ctx, item, io)
        except _Stopped:
            return
        except _Refused as refused:
            ctx.item_error(item.id, refused.code, refused.message)
            continue
        except Exception as exc:  # noqa: BLE001 - one chapter that cannot be rendered
            # the exception's own text may hold a path: only its kind goes back
            ctx.item_error(item.id, "failed", f"unexpected:{type(exc).__name__}")
            continue
        ctx.result(item.id, rendered)
    ctx.progress(total, total)


# -- the job --------------------------------------------------------------------------------


def _number(value: Any) -> bool:
    return isinstance(value, int | float) and not isinstance(value, bool)


def _integer(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _read_job(text: str) -> dict:
    """The job, its shape checked as far as the rendering reads it."""
    try:
        job = json.loads(text)
    except ValueError:
        raise _Refused("bad_request", "job_unreadable") from None
    if not isinstance(job, dict):
        raise _Refused("bad_request", "job_unreadable")
    if not _integer(job.get("format")) or job["format"] != FORMAT:
        raise _Refused("bad_request", "job_format")
    if job.get("kind") in placing.BOOKEND_KINDS:
        return _bookend_job(job)
    if job.get("kind") != "chapter":
        raise _Refused("bad_request", "job_format")
    voice, levels, placed = job.get("voice"), job.get("levels"), job.get("placing")
    tracks, chains = job.get("tracks"), job.get("chains")
    shaped = (
        isinstance(voice, dict) and isinstance(voice.get("audio"), str)
        and all(_integer(voice.get(k)) for k in ("size", "rate", "file_samples", "samples"))
        and voice["rate"] > 0 and isinstance(voice.get("takes"), list)
        and isinstance(job.get("relisten"), str)
        and isinstance(levels, dict) and all(_number(levels.get(k)) for k in LEVEL_KEYS)
        and isinstance(levels.get("levelling_db"), list) and len(levels["levelling_db"]) == 2
        and all(_number(v) for v in levels["levelling_db"])
        and isinstance(placed, dict) and all(_number(placed.get(k)) for k in PLACING_KEYS)
        and isinstance(tracks, dict)
        and all(isinstance(t, dict) and isinstance(t.get("decoded"), str)
                and _integer(t.get("samples")) for t in tracks.values())
        and isinstance(chains, list)
        and all(isinstance(c, dict) and isinstance(c.get("legs"), list) and c["legs"]
                and all(isinstance(leg, dict) and isinstance(leg.get("cue"), str)
                        and isinstance(leg.get("end"), dict)
                        and isinstance(leg["end"].get("how"), str) for leg in c["legs"])
                and (c.get("at") is None or (isinstance(c["at"], dict)
                     and isinstance(c["at"].get("segment"), str)
                     and c["at"].get("edge") in ("start", "end")))
                and (c.get("anchor") is None or (isinstance(c["anchor"], dict)
                     and _number(c["anchor"].get("track_s"))
                     and _integer(c["anchor"].get("pass"))))
                and (c.get("lead_in_s") is None or _number(c["lead_in_s"]))
                and all(leg["end"].get(k) is None or _number(leg["end"][k])
                        for leg in c["legs"] for k in ("fade_s", "until_s"))
                for c in chains)
    )  # fmt: skip
    if not shaped:
        raise _Refused("bad_request", "job_unreadable")
    for data in chains:
        if data.get("at") is None:
            raise _Refused("bad_request", "cue_without_at")
        for leg in data["legs"]:
            if leg.get("track") not in tracks:
                raise _Refused("bad_request", "track_unknown")
    early = job.get("ending_start")
    if early is not None and not (isinstance(early, dict) and _number(early.get("before_end_s"))
                                  and early.get("track") in tracks):  # fmt: skip
        raise _Refused("bad_request", "job_unreadable")
    return job


def _voice_shaped(voice: Any) -> bool:
    return (isinstance(voice, dict) and isinstance(voice.get("audio"), str)
            and all(_integer(voice.get(k)) for k in ("size", "rate", "file_samples", "samples"))
            and voice["rate"] > 0 and isinstance(voice.get("takes"), list))  # fmt: skip


def _bookend_job(job: dict) -> dict:
    """An opening's or an ending's job, its shape checked as far as the rendering reads it."""
    levels, tracks, part = job.get("levels"), job.get("tracks"), job.get("part")
    shaped = (
        _voice_shaped(job.get("voice")) and isinstance(job.get("relisten"), str)
        and isinstance(levels, dict)
        and all(_number(levels.get(k)) for k in ("bookend_level_lu", "bookend_duck_db"))
        and _number(job.get("voice_lufs"))
        and isinstance(tracks, dict) and isinstance(part, dict)
        and isinstance(part.get("track"), str) and isinstance(tracks.get(part["track"]), dict)
        and isinstance(tracks[part["track"]].get("decoded"), str)
        and _integer(tracks[part["track"]].get("samples"))
        and isinstance(part.get("vocal_free"), list)
        and all(isinstance(p, list) and len(p) == 2 and all(_number(x) for x in p)
                for p in part["vocal_free"])
        and (part.get("together") is None
             or (isinstance(part["together"], list) and len(part["together"]) == 2
                 and all(_integer(x) for x in part["together"])))
    )  # fmt: skip
    if not shaped:
        raise _Refused("bad_request", "job_unreadable")
    start, gain = job.get("continue_from"), job.get("continue_gain_db")
    if start is None and gain is None:
        return job
    samples = tracks[part["track"]]["samples"]
    if not (job["kind"] == "ending" and _integer(start) and 0 <= start < samples
            and _number(gain)):  # fmt: skip
        raise _Refused("bad_request", "job_unreadable")
    return job


_KINDS = ("loop", "jump", "entry", "stop", "cross")


def _point(value: Any) -> bool:
    return value is None or _integer(value)


def _transition_shaped(data: Any) -> bool:
    return (isinstance(data, dict) and data.get("kind") in _KINDS
            and isinstance(data.get("track"), str)
            and (data.get("to_track") is None or isinstance(data["to_track"], str))
            and _point(data.get("from")) and _point(data.get("to"))
            and isinstance(data.get("fade"), dict) and _integer(data["fade"].get("samples"))
            and isinstance(data["fade"].get("shape"), str))  # fmt: skip


def _proof_shaped(data: Any) -> bool:
    return (isinstance(data, dict) and isinstance(data.get("media"), str)
            and isinstance(data.get("pcm_sha256"), str) and data.get("form") in FORMS
            and isinstance(data.get("splices"), list) and data["splices"]
            and all(_integer(at) and at >= 0 for at in data["splices"])
            and _number(data.get("before_s")) and _number(data.get("after_s"))
            and isinstance(data.get("decode_changed"), bool))  # fmt: skip


def _cited(job: Mapping) -> list[str]:
    """The transitions the legs take, each once: carried by the job with its proof, both of
    the shape the rendering reads; without a proof, only one the job names in ``unheard``."""
    transitions, proofs = job.get("transitions", {}), job.get("proofs", {})
    unheard = job.get("unheard", [])
    if not isinstance(transitions, dict) or not isinstance(proofs, dict):
        raise _Refused("bad_request", "job_unreadable")
    if not isinstance(unheard, list) or not all(isinstance(i, str) for i in unheard):
        raise _Refused("bad_request", "job_unreadable")
    found: list[str] = []
    for data in job["chains"]:
        for leg in data["legs"]:
            enter, end = leg.get("enter"), leg["end"].get("transition")
            path = leg.get("path") or []
            named = [x for x in (enter, end) if x is not None]
            if not isinstance(path, list) or not all(isinstance(i, str) for i in (*path, *named)):
                raise _Refused("bad_request", "job_unreadable")
            for ident in (enter, *path, end):
                if ident is None or ident == "start" or ident in found:
                    continue
                if ident not in transitions or (ident not in proofs and ident not in unheard):
                    raise _Refused("bad_request", "not_supported")
                if not _transition_shaped(transitions[ident]):
                    raise _Refused("bad_request", "job_unreadable")
                if ident in proofs and not _proof_shaped(proofs[ident]):
                    raise _Refused("bad_request", "job_unreadable")
                found.append(ident)
    return found


def _confined(ctx: Any, path: str) -> Path:
    try:
        return confined(ctx, path)
    except OutsideRoot:
        raise _Refused("bad_request", "path_outside") from None


def _writable(ctx: Any, output: Path, relisten: Path, reads: tuple[Path, ...]) -> None:
    """The written paths, stricter than the read ones: ``output`` under ``build/chapters/``,
    ``relisten`` inside the excerpts' folder (never that folder itself), neither one a path
    the job reads, nor a parent or a child of one. Checked before anything is written or
    removed."""
    root = Path(ctx.worker.root).resolve()
    chapters = root.joinpath(*CHAPTERS_DIR.parts)
    excerpts = root.joinpath(*RELISTEN_DIR.parts)
    inside = (output != chapters and output.is_relative_to(chapters)
              and relisten != excerpts and relisten.is_relative_to(excerpts))  # fmt: skip
    crossed = any(w == r or w.is_relative_to(r) or r.is_relative_to(w)
                  for w in (output, relisten) for r in reads)  # fmt: skip
    if not inside or crossed:
        raise _Refused("bad_request", "write_outside")


def _chains(job: Mapping, voice: placing.Voice) -> tuple[placing.Chain, ...]:
    """The job's chains on ``voice``. The job's shape is checked and a segment no take holds
    is found here first (and the transitions, ``_cited``), so what ``placing.chains`` still
    raises is ``ValueError`` for an anchor the route does not reach; a route that cannot be
    played is ``route``. Anything else gets a neutral word."""
    held = {segment for take in voice.takes for segment in take.segments}
    if any(data["at"]["segment"] not in held for data in job["chains"]):
        raise _Refused("bad_request", "segment_unknown")
    try:
        found = placing.chains(job, voice)
    except NotImplementedError:
        raise _Refused("bad_request", "not_supported") from None
    except ValueError:
        raise _Refused("bad_request", "anchor_unreachable") from None
    except Exception:  # noqa: BLE001 - not expected after the checks above
        raise _Refused("bad_request", "placing_refused") from None
    try:
        for chain in found:
            placing.route(chain)
    except ValueError:
        raise _Refused("bad_request", "route") from None
    return found


def _stop_if_cancelled(ctx: Any) -> None:
    if ctx.cancelled:
        raise _Stopped


# -- reading --------------------------------------------------------------------------------


def _voice(data: Mapping, path: Path, io: Any) -> np.ndarray:
    """The voice, mono, float, at 48 kHz and ``data["samples"]`` long."""
    if not path.is_file():
        raise _Refused("missing_file", "voice_missing")
    if path.stat().st_size != data["size"]:
        raise _Refused("stale_input", "voice_size")
    wanted = data["samples"]
    if wanted != data["file_samples"] * RATE // data["rate"]:  # placing's own conversion
        raise _Refused("stale_input", "voice_samples")
    samples, rate = io.read_voice(path)
    if rate != data["rate"] or len(samples) != data["file_samples"]:
        raise _Refused("stale_input", "voice_samples")
    if rate != RATE:
        samples = io.resample(samples, rate, RATE)
    if abs(len(samples) - wanted) > ROUNDING:
        raise _Refused("stale_input", "voice_samples")
    if len(samples) > wanted:  # a resampler's rounding: a view, never a copy
        return samples[:wanted]
    if len(samples) < wanted:
        return np.concatenate([samples, np.zeros(wanted - len(samples), dtype=samples.dtype)])
    return samples


def _decoding(track: str, entry: Mapping, path: Path, io: Any) -> np.ndarray:
    if not path.is_file():
        raise _Refused("missing_file", f"decoded_missing:{track}")
    samples = io.read_pcm16(path)
    if pcm_sha256(samples) != entry["pcm_sha256"]:
        raise _Refused("stale_input", f"decoding_changed:{track}")
    return samples


def _leg_spans(chain: placing.Chain) -> list[tuple[placing.Span, ...]]:
    """What each leg plays: a leg's route is its path's spans plus one."""
    spans = iter(placing.route(chain))
    return [tuple(itertools.islice(spans, len(leg.path) + 1)) for leg in chain.legs]


def _leg_lengths(chain: placing.Chain) -> list[int]:
    return [sum(s.stop - s.start for s in spans) for spans in _leg_spans(chain)]


def _cue_gains(job: Mapping, index: int, chain: placing.Chain) -> tuple[CueGain, ...]:
    """Each leg's part of the chain's track and its gain; at a crossing the gain goes from one
    cue's to the other's over the length of the fade."""
    cues, at = [], 0
    legs = job["chains"][index]["legs"]
    for leg, data, length in zip(chain.legs, legs, _leg_lengths(chain), strict=True):
        sung = bool(job["tracks"][leg.track].get("sung"))
        crossed = at > 0 and leg.enter is not None and leg.enter.kind == "cross"
        ramp = leg.enter.fade_samples if crossed else None
        cues.append(CueGain(at, at + length, float(data.get("gain_db") or 0.0), sung, ramp))
        at += length
    return tuple(cues)


# -- each splice against the sound listened to ----------------------------------------------


def _zones(placed: list) -> list[tuple[int, int]]:
    """The samples of the track each splice changes (its fade), in the order of ``placed``. A
    leg's own fade-out is not one: the splices are compared on the track before it
    (``_unfaded``)."""
    zones = []
    for splice, at in placed:
        count = splice.fade_samples
        if splice.kind == "entry":
            zones.append((at, at + count))
        elif splice.kind == "stop":
            zones.append((at - count, at))
        else:
            zones.append((at - count // 2, at + count - count // 2))
    return zones


def _unfaded(tracks: Mapping[str, np.ndarray], chain: placing.Chain,
             track: np.ndarray) -> np.ndarray:  # fmt: skip
    """The chain's music track without the legs' own fade-outs (``end.how = "fade"``), on which
    the splices are compared: a fade-out of the plan over a splice is not a change of it."""
    if not any(leg.end_how == "fade" and leg.fade_samples > 0 for leg in chain.legs):
        return track
    legs = [dataclasses.replace(leg, fade_samples=0) if leg.end_how == "fade" else leg
            for leg in chain.legs]  # fmt: skip
    return music_track(tracks, legs)


def _heard_again(proof: Mapping, splice: placing.Splice,
                 decodings: Mapping[str, np.ndarray]) -> tuple | None:  # fmt: skip
    """The listening sound of ``splice`` made again as its proof says, and the places of its
    splices; ``None`` when it cannot be made."""
    try:
        return listen_sound(decodings, splice, proof["form"], proof["before_s"], proof["after_s"])
    except (ValueError, KeyError):
        return None


def _refused_splices(chain: placing.Chain, track: np.ndarray, job: Mapping,
                     decodings: Mapping[str, np.ndarray], heard: dict,
                     proof_paths: Mapping[str, Path], io: Any) -> list[str]:  # fmt: skip
    """The transitions of ``chain`` whose splice, as ``track`` plays it, is not the sound the
    owner listened to. ``heard`` keeps each sound read (or ``None`` without the kept file)."""
    placed = placed_splices(chain.legs)
    zones = _zones(placed)
    refused: list[str] = []
    for index, (splice, at) in enumerate(placed):
        if splice.id in refused:
            continue
        proof = job["proofs"].get(splice.id)
        if proof is None:  # named in ``unheard``: no sound to compare it with
            continue
        if splice.id not in heard:
            path = proof_paths[splice.id]
            heard[splice.id] = io.read_pcm16(path) if path.is_file() else None
        sound = heard[splice.id]
        if sound is None:  # without the kept file: the whole sound, by its digest
            again = _heard_again(proof, splice, decodings)
            if again is None or pcm_sha256(again[0]) != proof["pcm_sha256"]:
                refused.append(splice.id)
            continue
        others = [zone for number, zone in enumerate(zones) if number != index]
        low = max([0, *(e for s, e in others if s < at and e <= at)])
        high = min([len(track), *(s for s, e in others if s >= at and e > at)])
        if splice.kind == "entry":
            low = at
        elif splice.kind == "stop":
            high = at
        places = proof["splices"]
        middle = len(places) // 2
        heard_at = places[middle]
        half, rest = splice.fade_samples // 2, splice.fade_samples - splice.fade_samples // 2
        heard_low = places[middle - 1] + rest if middle > 0 else 0
        heard_high = places[middle + 1] - half if middle + 1 < len(places) else len(sound)
        before = max(0, min(at - low, heard_at - heard_low))
        after = max(0, min(high - at, heard_high - heard_at))
        verdict = compare_window(sound, heard_at, track[at - before : at + after], before,
                                 before=before, after=after,
                                 decode_changed=proof["decode_changed"])  # fmt: skip
        if verdict.how == "tolerance":  # only when the splice is at the same sample
            again = _heard_again(proof, splice, decodings)
            if again is None or tuple(again[1]) != tuple(places) or len(again[0]) != len(sound):
                refused.append(splice.id)
        elif verdict.how == "failed":
            refused.append(splice.id)
    return refused


def _chain_audio(ctx: Any, job: Mapping, chains: tuple[placing.Chain, ...],
                 decoded: Mapping[str, Path], proof_paths: Mapping[str, Path],
                 io: Any) -> tuple[list[ChainAudio], list[str]]:  # fmt: skip
    """Each chain's music track, before any gain, and its cues, and the transitions refused
    (each splice against its sound); the decodings of one chain are read, checked and let go
    before the next."""
    out: list[ChainAudio] = []
    refused: list[str] = []
    heard: dict = {}
    for index, chain in enumerate(chains):
        tracks: dict[str, np.ndarray] = {}
        for leg in chain.legs:
            if leg.track not in tracks:
                tracks[leg.track] = _decoding(leg.track, job["tracks"][leg.track],
                                              decoded[leg.track], io)  # fmt: skip
        _stop_if_cancelled(ctx)
        try:
            track = music_track(tracks, chain.legs)
        except NotImplementedError:
            raise _Refused("bad_request", "not_supported") from None
        except RenderInputError as error:
            raise _Refused("bad_request", error.code) from None
        compared = _unfaded(tracks, chain, track)
        for ident in _refused_splices(chain, compared, job, tracks, heard, proof_paths, io):
            if ident not in refused:
                refused.append(ident)
        del tracks
        out.append(ChainAudio(track, _cue_gains(job, index, chain)))
    return out, refused


def _mix(ctx: Any, job: Mapping, voice_path: Path, audio: list[ChainAudio],
         placement: placing.Placement, io: Any) -> MixOut:  # fmt: skip
    """Read the voice and mix; the voice and the chains' tracks are let go on return."""
    speech = _voice(job["voice"], voice_path, io)
    _stop_if_cancelled(ctx)
    try:
        return mix_chapter(speech, audio, placement, job["levels"])
    except RenderInputError as error:
        raise _Refused("bad_request", error.code) from None


# -- writing --------------------------------------------------------------------------------


def _windows(placement: placing.Placement,
             splices: list[tuple[int, ...]]) -> list[tuple[str, int, int]]:  # fmt: skip
    """Each chain's entry, each transition it takes and its end: ``(kind, start, stop)`` in
    the mix, within it."""
    found = []
    for placed, positions in zip(placement.chains, splices, strict=True):
        places = [("entry", placed.start, ENTRY)]
        places += [("splice", placed.start + at, SPLICE) for at in positions]
        places.append(("end", placed.end, END))
        for kind, at, (before, after) in places:
            found.append((kind, max(0, at - before), min(placement.length, at + after)))
    return found


def _write(output: Path, relisten: Path, samples: np.ndarray,
           windows: list[tuple[str, int, int]], io: Any) -> list[str]:  # fmt: skip
    """Write the mix then its excerpts (``windows``, slices of it); their names. On any
    failure nothing is left at ``output`` nor of the excerpts."""
    relisten.mkdir(parents=True, exist_ok=True)
    for old in relisten.iterdir():
        if EXCERPT.fullmatch(old.name) and (old.is_symlink() or old.is_file()):
            old.unlink()
    output.parent.mkdir(parents=True, exist_ok=True)
    attempted, names = [output], []
    try:
        io.write_flac16(output, samples, RATE)
        for number, (kind, start, stop) in enumerate(windows, 1):
            name = f"{number:02d}-{kind}.flac"
            attempted.append(relisten / name)
            io.write_flac16(relisten / name, samples[start:stop], RATE)
            names.append(name)
    except Exception:  # noqa: BLE001 - a disk full, a library error: the item fails whole
        for path in attempted:
            with contextlib.suppress(OSError):
                path.unlink(missing_ok=True)
        raise _Refused("failed", "write_failed") from None
    return names


# -- one chapter ----------------------------------------------------------------------------


def _render(ctx: Any, item: Any, io: Any) -> MusicRendered:
    job = _read_job(item.job)
    if job["kind"] != "chapter":
        return _render_bookend(ctx, item, job, io)
    output = _confined(ctx, item.output)
    voice_path = _confined(ctx, job["voice"]["audio"])
    relisten = _confined(ctx, job["relisten"])
    decoded = {track: _confined(ctx, entry["decoded"]) for track, entry in job["tracks"].items()}
    proof_paths = {ident: _confined(ctx, job["proofs"][ident]["media"])
                   for ident in _cited(job) if ident in job["proofs"]}  # fmt: skip
    _writable(ctx, output, relisten, (voice_path, *decoded.values(), *proof_paths.values()))
    try:
        voice = placing.voice_from_job(job["voice"])
    except (TypeError, ValueError):  # takes that are not [start, end, [segments]]
        raise _Refused("bad_request", "job_unreadable") from None
    chains = _chains(job, voice)
    limits = placing.limits(job["placing"])
    placement = placing.place(voice, chains, limits)
    if any(note.code == "past_outro" for note in placement.notes):
        raise _Refused("bad_request", "past_outro")
    early = _early(job, voice, placement, limits)
    tracks_read = [leg.track for chain in chains for leg in chain.legs]
    for track_id in tracks_read + ([job["ending_start"]["track"]] if early else []):
        entry = job["tracks"][track_id]
        if not isinstance(entry.get("pcm_sha256"), str) or entry.get("estimated"):
            raise _Refused("bad_request", f"not_decoded:{track_id}")
    audio, refused = _chain_audio(ctx, job, chains, decoded, proof_paths, io)
    if refused:  # a splice not proved: the chapter is not written
        return MusicRendered(
            output=item.output, samples=placement.length, voice_offset=placement.voice_offset,
            tail=placement.tail, cues=(), coverage=placing.coverage(voice, placement),
            warnings=(), relisten=(), refused=tuple(refused),
        )  # fmt: skip
    mixed_with = placement
    if early is not None:  # the ending's track, from its first sample to the end of the voice
        track_id, at, wanted = early
        entry = job["tracks"][track_id]
        pcm = _decoding(track_id, entry, decoded[track_id], io)
        count = placement.length - at
        if pcm.ndim != 2 or pcm.shape[1] != 2 or len(pcm) != entry["samples"]:
            raise _Refused("stale_input", f"decoding_changed:{track_id}")
        start = pcm[:count].astype(np.float32) / np.float32(32768.0)
        del pcm
        audio.append(ChainAudio(start, (CueGain(0, count, 0.0, bool(entry.get("sung"))),)))
        placed = placing.Placed(at, at + count, wanted, at - wanted)
        mixed_with = dataclasses.replace(placement, chains=(*placement.chains, placed))
    mixed = _mix(ctx, job, voice_path, audio, mixed_with, io)
    del audio
    _stop_if_cancelled(ctx)
    splices = [splice_positions(chain.legs) for chain in chains]
    windows = _windows(placement, splices)
    cues = _cues(job, chains, placement, mixed)
    warnings = _warnings(placement, mixed)
    if early is not None:
        track_id, at, wanted = early
        windows.append(("entry", max(0, at - ENTRY[0]), min(placement.length, at + ENTRY[1])))
        entry = job["tracks"][track_id]
        song = float(job["levels"]["song_gain_db"]) if entry.get("sung") else 0.0
        cues += (RenderedCue(
            id="ending_start", kind="ending_start", chain=len(chains), track=track_id,
            pcm_sha256=entry["pcm_sha256"], start_sample=at, end_sample=placement.length,
            track_to=placement.length - at, shift_s=(at - wanted) / RATE, path=(),
            gain_db=mixed.music_gain_db[-1] + song, end_gain_db=mixed.end_gains_db[-1],
        ),)  # fmt: skip
    elif job.get("ending_start") is not None:
        warnings += ("early_start_impossible",)
    names = _write(output, relisten, mixed.samples, windows, io)
    return MusicRendered(
        output=item.output,
        samples=placement.length,
        voice_offset=placement.voice_offset,
        tail=placement.tail,
        cues=cues,
        coverage=placing.coverage(voice, placement),
        warnings=warnings,
        relisten=tuple((PurePosixPath(job["relisten"]) / name).as_posix() for name in names),
    )


def _early(job: Mapping, voice: placing.Voice, placement: placing.Placement,
           limits: placing.Limits) -> tuple[str, int, int] | None:  # fmt: skip
    """The early start of the ending the job asks for (``ending_start``): its track, the mix
    sample where it starts (``placing.early_start``) and the one wanted; None when the job asks
    for none or it cannot start (a track shorter than what is left of the chapter included)."""
    early = job.get("ending_start")
    if early is None:
        return None
    before = round(float(early["before_end_s"]) * RATE)
    at = placing.early_start(voice, placement, before, limits)
    track_id = early["track"]
    if at is None or placement.length - at > job["tracks"][track_id]["samples"]:
        return None
    wanted = placement.voice_offset + (voice.takes[-1].end if voice.takes else 0) - before
    return track_id, at, wanted


def _cues(job: Mapping, chains: tuple[placing.Chain, ...], placement: placing.Placement,
          mixed: MixOut) -> tuple[RenderedCue, ...]:  # fmt: skip
    """Each leg as rendered; its gain is the chapter's constant gain of the music plus the
    cue's own (and ``song_gain_db`` for a sung track)."""
    song = float(job["levels"]["song_gain_db"])
    out = []
    for index, (chain, placed) in enumerate(zip(chains, placement.chains, strict=True)):
        at = placed.start
        legs = job["chains"][index]["legs"]
        for leg, data, spans in zip(chain.legs, legs, _leg_spans(chain), strict=True):
            length = sum(s.stop - s.start for s in spans)
            entry = job["tracks"][leg.track]
            gain = mixed.music_gain_db[index] + float(data.get("gain_db") or 0.0)
            out.append(RenderedCue(
                id=leg.cue, kind="cue", chain=index, track=leg.track,
                pcm_sha256=entry["pcm_sha256"], start_sample=at, end_sample=at + length,
                track_to=spans[-1].stop if spans else 0, shift_s=placed.shift / RATE,
                path=tuple(s.id for s in leg.path),
                gain_db=gain + (song if entry.get("sung") else 0.0),
            ))  # fmt: skip
            at += length
    return tuple(out)


def _warnings(placement: placing.Placement, mixed: MixOut) -> tuple[str, ...]:
    """Closed codes: each note of the placing as ``<code>:<chain index>``, then
    ``clipped:<N>`` when N sample frames of voice and music summed pass full scale."""
    found = [f"{note.code}:{note.chain}" for note in placement.notes]
    if mixed.clipped:
        found.append(f"clipped:{mixed.clipped}")
    return tuple(found)


# -- an opening or an ending ------------------------------------------------------------------


def _render_bookend(ctx: Any, item: Any, job: Mapping, io: Any) -> MusicRendered:
    """The voice cut into its takes at the job's bounds, each placed in the track
    (``placing.place_lines``) and mixed over it, played whole (``music_mix.mix_bookend``).
    A line that does not fit before the track's end is refused (``line_overflow``)."""
    track_id = job["part"]["track"]
    entry = job["tracks"][track_id]
    output = _confined(ctx, item.output)
    voice_path = _confined(ctx, job["voice"]["audio"])
    relisten = _confined(ctx, job["relisten"])
    decoded = _confined(ctx, entry["decoded"])
    _writable(ctx, output, relisten, (voice_path, decoded))
    try:
        voice = placing.voice_from_job(job["voice"])
    except (TypeError, ValueError):
        raise _Refused("bad_request", "job_unreadable") from None
    if not isinstance(entry.get("pcm_sha256"), str) or entry.get("estimated"):
        raise _Refused("bad_request", f"not_decoded:{track_id}")
    lines, pauses = placing.lines_of(voice)
    free = placing.free_samples(job["part"]["vocal_free"])
    # an ending that goes on from the last chapter: its mix starts at that sample of the track
    begin = job.get("continue_from") or 0
    together = placing.held_takes(voice, job["part"].get("together"))
    placed = placing.place_lines(job["kind"], lines, pauses, entry["samples"], free,
                                 offset=begin, together=together)  # fmt: skip
    if placed.overflow:
        raise _Refused("bad_request", "line_overflow")
    pcm = _decoding(track_id, entry, decoded, io)
    if pcm.ndim != 2 or pcm.shape[1] != 2 or len(pcm) != entry["samples"]:
        raise _Refused("stale_input", f"decoding_changed:{track_id}")
    _stop_if_cancelled(ctx)
    speech = _voice(job["voice"], voice_path, io)
    cut = [speech[start:end] for start, end in lines]
    del speech
    starts = [at - begin for at in placed.starts]
    rise = {} if job.get("continue_from") is None else {
        "rise": RISE, "start_gain_db": float(job["continue_gain_db"])}  # fmt: skip
    try:
        mixed = mix_bookend(cut, starts, pcm[begin:].astype(np.float32) / np.float32(32768.0),
                            job["levels"], float(job["voice_lufs"]), **rise)  # fmt: skip
    except RenderInputError as error:
        raise _Refused("bad_request", error.code) from None
    del pcm, cut
    _stop_if_cancelled(ctx)
    length = len(mixed.samples)
    ends = [at + end - start for at, (start, end) in zip(starts, lines, strict=True)]
    windows = [("line", max(0, at - LINE[0]), min(length, at + LINE[1]))
               for at in starts]  # fmt: skip
    names = _write(output, relisten, mixed.samples, windows, io)
    warnings = []
    if entry.get("sung"):
        warnings += [f"line_on_song:{i + 1}" for i in placing.on_song(placed.starts, lines, free)]
    if mixed.clipped:
        warnings.append(f"clipped:{mixed.clipped}")
    cue = RenderedCue(
        id=job["kind"], kind=job["kind"], chain=0, track=track_id,
        pcm_sha256=entry["pcm_sha256"], start_sample=0, end_sample=length,
        track_to=begin + length, shift_s=0.0, path=(), gain_db=mixed.music_gain_db[0],
    )  # fmt: skip
    return MusicRendered(
        output=item.output, samples=length, voice_offset=0,
        tail=length - max(ends, default=0), cues=(cue,), coverage=1.0 if lines else 0.0,
        warnings=tuple(warnings),
        relisten=tuple((PurePosixPath(job["relisten"]) / name).as_posix() for name in names),
    )  # fmt: skip
