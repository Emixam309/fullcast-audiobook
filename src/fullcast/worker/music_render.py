"""The ``music_render`` op: a chapter's job to its mix (no GPU).

Each item is a job (``fullcast.music.jobs``, its JSON text) that the host resolved entirely:
the voice and its takes, the decodings, the chains to lay, the levels. The worker reads the
voice and the decodings, builds each chain's music track (``music_geometry.music_track``),
places the chains (``placing.place``, the very code of the host's check), levels and mixes them
under the voice (``music_mix.mix_chapter``), then writes the mix at ``output`` (a provisional
name the host renames) and the excerpts to listen to again in the job's ``relisten`` folder.
It opens no file of ``music/`` and no timeline.

Every path of the job, read or written, must lie under the project root
(``music_files.confined``). An item fails alone, and leaves nothing at ``output``:

- ``bad_request``: a job that cannot be read, of an unknown format, with a path outside the
  root, a written path outside its own folder (``output`` under ``build/chapters/``,
  ``relisten`` inside ``build/music/relisten/``, neither one on or around a path read), or
  one the rendering does not do (a track never decoded, a segment no take holds, an anchor
  the route does not reach, what is not rendered yet, music past ``outro_max``: the rendering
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
from fullcast.worker.music_geometry import RenderInputError, music_track
from fullcast.worker.music_mix import ChainAudio, CueGain, MixOut, mix_chapter
from fullcast.worker.protocol import MusicRendered, RenderedCue

RATE = placing.RATE
ENTRY = (5 * RATE, 15 * RATE)  # an entry's excerpt: before and after the cue's start
END = (15 * RATE, 5 * RATE)  # an end's excerpt: before and after the cue's end
EXCERPT = re.compile(r"\d+-[a-z_]+\.flac")  # the name of an excerpt this op writes
LEVEL_KEYS = ("under_voice_lu", "pause_lift_db", "pause_min_s", "song_gain_db")  # numbers
RELISTEN_DIR = paths.BUILD_DIR / "relisten"  # the excerpts' folder; a job's is one inside it
ROUNDING = 2  # the samples a resampler's rounding may add or leave out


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
    if not _integer(job.get("format")) or job["format"] != FORMAT or job.get("kind") != "chapter":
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
                and all(leg["end"].get("fade_s") is None or _number(leg["end"]["fade_s"])
                        for leg in c["legs"])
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
    return job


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
    is found here first, so what ``placing.chains`` still raises is what its docstring names:
    ``ValueError`` for an anchor the route does not reach, ``NotImplementedError`` for what is
    not placed yet. Anything else gets a neutral word."""
    held = {segment for take in voice.takes for segment in take.segments}
    if any(data["at"]["segment"] not in held for data in job["chains"]):
        raise _Refused("bad_request", "segment_unknown")
    try:
        return placing.chains(job, voice)
    except NotImplementedError:
        raise _Refused("bad_request", "not_supported") from None
    except ValueError:
        raise _Refused("bad_request", "anchor_unreachable") from None
    except Exception:  # noqa: BLE001 - not expected after the checks above
        raise _Refused("bad_request", "placing_refused") from None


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


def _leg_lengths(chain: placing.Chain) -> list[int]:
    try:
        return [placing.route_length(dataclasses.replace(chain, legs=(leg,)))
                for leg in chain.legs]  # fmt: skip
    except NotImplementedError:
        raise _Refused("bad_request", "not_supported") from None


def _chain_audio(ctx: Any, job: Mapping, chains: tuple[placing.Chain, ...],
                 decoded: Mapping[str, Path], io: Any) -> list[ChainAudio]:  # fmt: skip
    """Each chain's music track, before any gain, and its cues; the decodings of one chain
    are read, checked and let go before the next."""
    out = []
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
        del tracks
        cues, at = [], 0
        legs = job["chains"][index]["legs"]
        for leg, data, length in zip(chain.legs, legs, _leg_lengths(chain), strict=True):
            sung = bool(job["tracks"][leg.track].get("sung"))
            cues.append(CueGain(at, at + length, float(data.get("gain_db") or 0.0), sung))
            at += length
        out.append(ChainAudio(track, tuple(cues)))
    return out


def _mix(ctx: Any, job: Mapping, voice_path: Path, decoded: Mapping[str, Path],
         chains: tuple[placing.Chain, ...], placement: placing.Placement,
         io: Any) -> MixOut:  # fmt: skip
    """Read, build and mix; the voice and the chains' tracks are let go on return."""
    audio = _chain_audio(ctx, job, chains, decoded, io)
    speech = _voice(job["voice"], voice_path, io)
    _stop_if_cancelled(ctx)
    try:
        return mix_chapter(speech, audio, placement, job["levels"])
    except RenderInputError as error:
        raise _Refused("bad_request", error.code) from None


# -- writing --------------------------------------------------------------------------------


def _windows(placement: placing.Placement) -> list[tuple[str, int, int]]:
    """Each chain's entry and end: ``(kind, start, stop)`` in the mix, within it."""
    found = []
    for placed in placement.chains:
        for kind, at, (before, after) in (("entry", placed.start, ENTRY),
                                          ("end", placed.end, END)):  # fmt: skip
            found.append((kind, max(0, at - before), min(placement.length, at + after)))
    return found


def _write(output: Path, relisten: Path, samples: np.ndarray, placement: placing.Placement,
           io: Any) -> list[str]:  # fmt: skip
    """Write the mix then its excerpts (slices of it); their names. On any failure nothing
    is left at ``output`` nor of the excerpts."""
    relisten.mkdir(parents=True, exist_ok=True)
    for old in relisten.iterdir():
        if EXCERPT.fullmatch(old.name) and (old.is_symlink() or old.is_file()):
            old.unlink()
    output.parent.mkdir(parents=True, exist_ok=True)
    attempted, names = [output], []
    try:
        io.write_flac16(output, samples, RATE)
        for number, (kind, start, stop) in enumerate(_windows(placement), 1):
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
    output = _confined(ctx, item.output)
    voice_path = _confined(ctx, job["voice"]["audio"])
    relisten = _confined(ctx, job["relisten"])
    decoded = {track: _confined(ctx, entry["decoded"]) for track, entry in job["tracks"].items()}
    _writable(ctx, output, relisten, (voice_path, *decoded.values()))
    try:
        voice = placing.voice_from_job(job["voice"])
    except (TypeError, ValueError):  # takes that are not [start, end, [segments]]
        raise _Refused("bad_request", "job_unreadable") from None
    chains = _chains(job, voice)
    placement = placing.place(voice, chains, placing.limits(job["placing"]))
    if any(note.code == "past_outro" for note in placement.notes):
        raise _Refused("bad_request", "past_outro")
    for chain in chains:
        for leg in chain.legs:
            entry = job["tracks"][leg.track]
            if not isinstance(entry.get("pcm_sha256"), str) or entry.get("estimated"):
                raise _Refused("bad_request", f"not_decoded:{leg.track}")
    mixed = _mix(ctx, job, voice_path, decoded, chains, placement, io)
    _stop_if_cancelled(ctx)
    names = _write(output, relisten, mixed.samples, placement, io)
    return MusicRendered(
        output=item.output,
        samples=placement.length,
        voice_offset=placement.voice_offset,
        tail=placement.tail,
        cues=_cues(job, chains, placement, mixed),
        coverage=placing.coverage(voice, placement),
        warnings=_warnings(placement, mixed),
        relisten=tuple((PurePosixPath(job["relisten"]) / name).as_posix() for name in names),
    )


def _cues(job: Mapping, chains: tuple[placing.Chain, ...], placement: placing.Placement,
          mixed: MixOut) -> tuple[RenderedCue, ...]:  # fmt: skip
    """Each leg as rendered; its gain is the chapter's constant gain of the music plus the
    cue's own (and ``song_gain_db`` for a sung track)."""
    song = float(job["levels"]["song_gain_db"])
    out = []
    for index, (chain, placed) in enumerate(zip(chains, placement.chains, strict=True)):
        at = placed.start
        legs = job["chains"][index]["legs"]
        for leg, data, length in zip(chain.legs, legs, _leg_lengths(chain), strict=True):
            entry = job["tracks"][leg.track]
            spans = placing.route(dataclasses.replace(chain, legs=(leg,)))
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
    ``peak_lowered`` (the music gave way to the peak somewhere) and ``voice_over_peak``."""
    found = [f"{note.code}:{note.chain}" for note in placement.notes]
    if mixed.lowered_frames:
        found.append("peak_lowered")
    if mixed.voice_over_peak:
        found.append("voice_over_peak")
    return tuple(found)
