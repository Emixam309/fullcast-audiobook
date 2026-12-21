"""The ``music_splice`` op (no GPU): a transition's listening sound, a passage of a track, and
the check of a kept transition against the sound the owner heard.

Each item's ``spec`` is a JSON text the host resolved entirely (``fullcast.music.proofs``);
every path in it is relative to the project root, and one that leaves it is ``bad_request``.
Its ``mode``:

- ``listen``: the listening sound of ``transition`` in ``form``
  (``music_listen.listen_sound``, the very geometry of the rendering), without any gain,
  written to ``output`` as 16-bit FLAC; the result gives its samples, their digest and the
  place of each splice in it;
- ``extract``: the samples ``[from, to)`` of ``track``'s decoding, as they are (no gain, no
  fade), written to ``output``;
- ``verify``: the listening sound made again from the decodings in place, compared with the
  sound heard (``proof.media``) by ``music_listen.compare``; nothing is written. A
  ``tolerance`` verdict also needs every splice at the sample it was heard at. Without the
  file heard, only ``same`` is possible, by the digest of the sound made again
  (``proof.pcm_sha256``).
- ``heard``: a sound heard and decided elsewhere (``media``, imported into the project): the
  digest of its samples, and the place of each splice in the window it was heard in
  (``form``, ``before_s``, ``after_s``), as the rendering's geometry puts them; nothing is
  written. ``missing_file`` when the sound is not there.

A sound is written only under ``build/music/`` and never on a path the item reads, so a sound
heard (kept under ``review/``) is never written over. Error codes: ``bad_request`` (a spec that
cannot be read, a path outside the root or a written path outside ``build/music/``, a form
that does not suit the transition, a passage outside the track, what the geometry refuses),
``missing_file`` (a decoding not there), ``stale_input`` (a decoding whose digest is not the
spec's), ``failed`` (anything else). Messages are closed codes, with a track id where one says
which track: never a path.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import numpy as np

from fullcast.music import paths, placing
from fullcast.worker import music_io
from fullcast.worker.music_files import OutsideRoot, confined, pcm_sha256
from fullcast.worker.music_geometry import RenderInputError
from fullcast.worker.music_listen import FORMS, compare, listen_sound
from fullcast.worker.protocol import MusicSpliced

MODES = ("listen", "extract", "verify", "heard")


class _Refused(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def music_splice(ctx: Any, params: Any, *, io: Any = music_io) -> None:
    total = len(params.items)
    for done, item in enumerate(params.items):
        if ctx.cancelled:
            return
        ctx.progress(done, total)
        try:
            ctx.result(item.id, _one(ctx, item, io))
        except _Refused as refused:
            ctx.item_error(item.id, refused.code, refused.message)
        except Exception as exc:  # noqa: BLE001 - one item that cannot be made
            ctx.item_error(item.id, "failed", f"unexpected:{type(exc).__name__}")
    ctx.progress(total, total)


def _integer(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _number(value: Any) -> bool:
    return isinstance(value, int | float) and not isinstance(value, bool)


def _confined(ctx: Any, path: Any) -> Path:
    try:
        return confined(ctx, path)
    except OutsideRoot:
        raise _Refused("bad_request", "path_outside") from None


def _read_spec(text: str) -> dict:
    try:
        spec = json.loads(text)
    except ValueError:
        raise _Refused("bad_request", "spec_unreadable") from None
    tracks = spec.get("tracks") if isinstance(spec, dict) else None
    shaped = all(isinstance(t, dict) and isinstance(t.get("decoded"), str)
                 and isinstance(t.get("pcm_sha256"), str)
                 for t in (tracks or {}).values())  # fmt: skip
    if not (isinstance(spec, dict) and spec.get("mode") in MODES and isinstance(tracks, dict)
            and shaped):  # fmt: skip
        raise _Refused("bad_request", "spec_unreadable")
    return spec


def _decodings(ctx: Any, spec: dict, wanted: list[str], io: Any) -> dict[str, np.ndarray]:
    """The decodings of ``wanted``, each checked against the digest of the spec."""
    found = {}
    for track in dict.fromkeys(wanted):
        entry = spec["tracks"].get(track)
        if entry is None:
            raise _Refused("bad_request", f"track_unknown:{track}")
        path = _confined(ctx, entry["decoded"])
        if not path.is_file():
            raise _Refused("missing_file", f"decoded_missing:{track}")
        samples = io.read_pcm16(path)
        if pcm_sha256(samples) != entry["pcm_sha256"]:
            raise _Refused("stale_input", f"decoding_changed:{track}")
        found[track] = samples
    return found


def _splice(spec: dict) -> placing.Splice:
    data = spec.get("transition")
    shaped = (isinstance(data, dict) and isinstance(data.get("id"), str)
              and data.get("kind") in ("loop", "jump", "entry", "stop", "cross")
              and isinstance(data.get("track"), str)
              and (data.get("to_track") is None or isinstance(data["to_track"], str))
              and all(data.get(k) is None or _integer(data[k]) for k in ("from", "to"))
              and isinstance(data.get("fade"), dict) and _integer(data["fade"].get("samples"))
              and isinstance(data["fade"].get("shape"), str))  # fmt: skip
    if not shaped:
        raise _Refused("bad_request", "spec_unreadable")
    return placing.splice_from_job(data["id"], data)


def _sound(decodings: dict, splice: placing.Splice, form: Any, before_s: Any,
           after_s: Any) -> tuple[np.ndarray, tuple[int, ...]]:  # fmt: skip
    if form not in FORMS or not _number(before_s) or not _number(after_s):
        raise _Refused("bad_request", "spec_unreadable")
    try:
        return listen_sound(decodings, splice, form, before_s, after_s)
    except RenderInputError as error:
        raise _Refused("bad_request", error.code) from None
    except ValueError:
        raise _Refused("bad_request", "form") from None


def _output(ctx: Any, item: Any, reads: list[Path]) -> Path:
    """Where a sound is written: under ``build/music/``, never on or around a path read."""
    output = _confined(ctx, item.output)
    build = Path(ctx.worker.root).resolve().joinpath(*paths.BUILD_DIR.parts)
    crossed = any(output == r or output.is_relative_to(r) or r.is_relative_to(output)
                  for r in reads)  # fmt: skip
    if not output.is_relative_to(build) or output == build or crossed:
        raise _Refused("bad_request", "write_outside")
    return output


def _write(output: Path, samples: np.ndarray, io: Any) -> None:
    output.parent.mkdir(parents=True, exist_ok=True)
    io.write_flac16(output, samples, placing.RATE)


def _one(ctx: Any, item: Any, io: Any) -> MusicSpliced:
    spec = _read_spec(item.spec)
    mode = spec["mode"]
    reads = [_confined(ctx, t["decoded"]) for t in spec["tracks"].values()]
    if mode == "extract":
        track, start, stop = spec.get("track"), spec.get("from"), spec.get("to")
        if not (isinstance(track, str) and _integer(start) and _integer(stop)):
            raise _Refused("bad_request", "spec_unreadable")
        output = _output(ctx, item, reads)
        samples = _decodings(ctx, spec, [track], io)[track]
        if not 0 <= start < stop <= len(samples):
            raise _Refused("bad_request", f"passage_outside:{track}")
        passage = np.ascontiguousarray(samples[start:stop])
        _write(output, passage, io)
        return MusicSpliced(item.output, len(passage), pcm_sha256(passage))
    splice = _splice(spec)
    tracks = [splice.track] + ([splice.to_track] if splice.to_track else [])
    if mode == "listen":
        output = _output(ctx, item, reads)
        decodings = _decodings(ctx, spec, tracks, io)
        sound, places = _sound(decodings, splice, spec.get("form"), spec.get("before_s"),
                               spec.get("after_s"))  # fmt: skip
        _write(output, sound, io)
        return MusicSpliced(item.output, len(sound), pcm_sha256(sound), tuple(places))
    if mode == "heard":
        return _heard(ctx, spec, splice, tracks, io)
    return _verify(ctx, spec, splice, tracks, io)


def _verify(ctx: Any, spec: dict, splice: placing.Splice, tracks: list[str],
            io: Any) -> MusicSpliced:  # fmt: skip
    proof, changed = spec.get("proof"), spec.get("decode_changed")
    if not (isinstance(proof, dict) and isinstance(proof.get("media"), str)
            and isinstance(proof.get("pcm_sha256"), str) and isinstance(changed, bool)
            and isinstance(proof.get("splices"), list)):  # fmt: skip
        raise _Refused("bad_request", "spec_unreadable")
    media = _confined(ctx, proof["media"])
    decodings = _decodings(ctx, spec, tracks, io)
    sound, places = _sound(decodings, splice, proof.get("form"), proof.get("before_s"),
                           proof.get("after_s"))  # fmt: skip
    digest = pcm_sha256(sound)
    if not media.is_file():  # without the sound heard: the same samples, by their digest
        how = "same" if digest == proof["pcm_sha256"] else "failed"
        return MusicSpliced("", len(sound), digest, tuple(places), how, 0, None)
    verdict = compare(io.read_pcm16(media), sound, decode_changed=changed)
    how = verdict.how
    if how == "tolerance" and list(places) != list(proof["splices"]):
        how = "failed"  # a tolerance keeps every splice at the sample it was heard at
    return MusicSpliced("", len(sound), digest, tuple(places), how, verdict.max_diff,
                        verdict.residual_db)  # fmt: skip


def _heard(ctx: Any, spec: dict, splice: placing.Splice, tracks: list[str],
           io: Any) -> MusicSpliced:  # fmt: skip
    """A sound heard elsewhere: its digest, and where the geometry places its splices."""
    if not isinstance(spec.get("media"), str):
        raise _Refused("bad_request", "spec_unreadable")
    media = _confined(ctx, spec["media"])
    if not media.is_file():
        raise _Refused("missing_file", "heard_missing")
    decodings = _decodings(ctx, spec, tracks, io)
    _, places = _sound(decodings, splice, spec.get("form"), spec.get("before_s"),
                       spec.get("after_s"))  # fmt: skip
    heard = io.read_pcm16(media)
    return MusicSpliced("", len(heard), pcm_sha256(heard), tuple(places))
