"""Messages between the host and the GPU worker (protocol version 1).

Shared by both sides; standard library only, so the host can import it without torch.

Transport
---------
One JSON object per line, UTF-8, on the worker's stdin (host to worker) and stdout (worker to
host). Every message has ``"v"`` (the protocol version) and ``"type"``. Anything the worker's
libraries print goes to its stderr, never to stdout. A line that is not a valid message is
ignored by the reader and noted in the worker log.

Paths in messages are relative to the project folder, with forward slashes. Folders outside
the project are mounted read-only and given as absolute paths in the worker's file system.

Host to worker
--------------
``heartbeat``  ``{}``. Sent every few seconds. Without any message from the host for its
               heartbeat timeout, or when its stdin closes, the worker stops its engines and
               exits.
``request``    ``{"id", "op", "params"}``. One request runs at a time; ``params`` is the
               ``to_dict`` of the op's params class (``OPS``).
``cancel``     ``{"id"}``. Finish the item in progress, start no other, then send ``done``
               with ``cancelled: true``. Also kept for a request sent but not started yet
               (it then ends at once with ``count: 0``); a cancel for an id with no request
               sent is ignored and never applies to a later request.
``release``    ``{}``. Stop every engine and free the GPU memory; answered by ``released``.
               The next request starts its engine again.
``shutdown``   ``{}``. Stop the engines, send ``bye`` and exit.

Worker to host
--------------
``ready``      ``{"protocol", "version", "pid"}``. First message, once the worker listens.
``progress``   ``{"id", "phase", "done", "total"}``. ``phase`` is ``loading`` while a request
               reads its inputs or an engine starts (the host allows it a longer silence),
               ``starting`` while references are encoded or the speech engine really starts
               (the same, and nothing can be interrupted: a stop or pause removes the
               worker), ``working`` otherwise. (``starting`` came without a new protocol
               version: the worker runs the host's own package, mounted in the container,
               so a host and a worker never differ in it.) Sent at
               least once per item; the host takes a long silence as a stalled engine.
``result``     ``{"id", "item", "data"}``. One item finished; ``data`` is the ``to_dict`` of
               the op's result class. Sent as soon as the item is done, so a crash loses
               only the items in progress.
``item_error`` ``{"id", "item", "code", "message"}``. One item failed; the others go on.
``done``       ``{"id", "count", "cancelled"}``. The request is over.
``error``      ``{"id", "code", "message"}``. The whole request failed (``id`` is null for a
               message the worker could not read). ``message`` may hold story text.
``released``   ``{"cuda_initialized"}``. Engines stopped. ``cuda_initialized`` is true if the
               worker's own process holds a CUDA context, which would keep GPU memory.
``bye``        ``{}``. Last message before a clean exit.

Ops and the step count
----------------------
``synthesize`` (``SynthesizeParams`` -> ``TakeOutput``), ``transcribe`` (``TranscribeParams``
-> ``Transcript``), ``align_text`` (``AlignParams`` -> ``Alignment``), ``embed``
(``EmbedParams`` -> ``Embedding``), ``cut_audio`` (``CutParams`` -> ``CutAudio``, no GPU: a
window of a recording for a voice reference), ``encode_m4b`` (``EncodeParams`` -> ``Encoded``,
no GPU: the chapters of a volume as one m4b, with ffmpeg), and ``probe`` (``ProbeParams`` ->
``ProbeOutput``), a diagnostic that holds a small buffer on the GPU until ``release``.

A synthesis engine is built for one diffusion step count. Each ``synthesize`` request carries
one ``EngineConfig``; the worker restarts its engine when the config differs from the running
one, inside the same container. The host groups takes by step count to keep restarts few.
"""

from __future__ import annotations

import dataclasses
import json
import types
import typing
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

# Defined with the checks (host-safe, standard library only) and sent as they are.
from fullcast.quality.phonemes import Phoneme
from fullcast.quality.transcript import Transcript, VoiceDistances, Word
from fullcast.quality.verdict import Verdict

PROTOCOL_VERSION = 1

HOST_TYPES = ("heartbeat", "request", "cancel", "release", "shutdown")
WORKER_TYPES = (
    "ready",
    "progress",
    "result",
    "item_error",
    "done",
    "error",
    "released",
    "bye",
)
PHASES = ("loading", "starting", "working")
# Error codes. Anything else received from a worker is read as "failed". ``missing_file``: an
# input file of one item does not exist (reported by the host for outside files, by the
# worker for files inside the project).
# ``stale_input``: an input file's content differs from the hash its item was planned with.
ERROR_CODES = (
    "not_implemented",
    "unknown_op",
    "bad_request",
    "failed",
    "protocol",
    "missing_file",
    "stale_input",
)


class ProtocolError(ValueError):
    """A line that is not a valid message."""


# -- messages ------------------------------------------------------------------------------


def encode(kind: str, **fields: Any) -> bytes:
    """One message as a UTF-8 JSON line."""
    if kind not in HOST_TYPES and kind not in WORKER_TYPES:
        raise ValueError(f"unknown message type {kind!r}")
    record = {"v": PROTOCOL_VERSION, "type": kind, **fields}
    text = json.dumps(record, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    return text.encode("utf-8") + b"\n"


def decode(line: bytes | str, allowed: Sequence[str] = HOST_TYPES + WORKER_TYPES) -> dict:
    """Parse one line. Raises ProtocolError unless it is a message of an ``allowed`` type."""
    try:
        record = json.loads(line)
    except (ValueError, UnicodeDecodeError) as exc:
        raise ProtocolError("not JSON") from exc
    if not isinstance(record, dict):
        raise ProtocolError("not a JSON object")
    if record.get("v") != PROTOCOL_VERSION:
        raise ProtocolError(f"protocol version {record.get('v')!r}, expected {PROTOCOL_VERSION}")
    if record.get("type") not in allowed:
        raise ProtocolError(f"unexpected message type {record.get('type')!r}")
    return record


# -- typed payloads ------------------------------------------------------------------------


def to_dict(value: Any) -> Any:
    """A payload dataclass as plain JSON values."""
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        return {f.name: to_dict(getattr(value, f.name)) for f in dataclasses.fields(value)}
    if isinstance(value, list | tuple):
        return [to_dict(v) for v in value]
    return value


def _convert(hint: Any, value: Any, where: str) -> Any:
    origin = typing.get_origin(hint)
    if origin in (typing.Union, types.UnionType):
        options = typing.get_args(hint)
        if value is None and type(None) in options:
            return None
        for option in options:
            if option is type(None):
                continue
            try:
                return _convert(option, value, where)
            except ProtocolError:
                continue
        raise ProtocolError(f"{where}: unexpected value {value!r:.60}")
    if origin is tuple:
        if not isinstance(value, list | tuple):
            raise ProtocolError(f"{where}: expected a list")
        (item,) = (a for a in typing.get_args(hint) if a is not Ellipsis)
        return tuple(_convert(item, v, f"{where}[{i}]") for i, v in enumerate(value))
    if dataclasses.is_dataclass(hint):
        return from_dict(hint, value, where)
    if hint is float:
        if isinstance(value, bool) or not isinstance(value, int | float):
            raise ProtocolError(f"{where}: expected a number")
        return float(value)
    if hint in (int, str, bool):
        if not isinstance(value, hint) or (hint is int and isinstance(value, bool)):
            raise ProtocolError(f"{where}: expected {hint.__name__}")
        return value
    if hint is Any:
        return value
    raise TypeError(f"unsupported field type {hint!r}")


def from_dict(cls: type, data: Any, where: str = "") -> Any:
    """Build payload dataclass ``cls`` from JSON values, checking every field."""
    where = where or cls.__name__
    if not isinstance(data, Mapping):
        raise ProtocolError(f"{where}: expected an object")
    hints = typing.get_type_hints(cls)
    known = {f.name: f for f in dataclasses.fields(cls)}
    unknown = set(data) - set(known)
    if unknown:
        raise ProtocolError(f"{where}: unknown fields {sorted(unknown)}")
    values = {}
    for name, f in known.items():
        if name in data:
            values[name] = _convert(hints[name], data[name], f"{where}.{name}")
        elif f.default is dataclasses.MISSING and f.default_factory is dataclasses.MISSING:
            raise ProtocolError(f"{where}: missing field {name!r}")
    return cls(**values)


@dataclass(frozen=True)
class EngineConfig:
    """What a synthesis engine is built for; a different config restarts the engine.

    ``loras``: every LoRA folder the volume may ask for. Their slots and rank are fixed when
    the engine starts, so they are given once for the whole volume: a later request with the
    same step count and LoRAs among these reuses the running engine.
    """

    steps: int
    max_sequences: int
    loras: tuple[str, ...] = ()
    # the voice drift embeds the windows of a take in one batch (``[engine]
    # batch_voice_windows``); a judging setting, it never restarts the engine
    batch_voice_windows: bool = False
    # ``[engine] plausible_word`` (``quality.forced``); a judging setting, as above
    plausible_word: float | None = None
    # ``[text] numbers = "spoken"``: numbers heard are compared in words; a judging setting
    spoken_numbers: bool = False


@dataclass(frozen=True)
class Take:
    """One line to synthesize: its first seed, then the next ones while its takes are refused.

    ``id`` is the cache key; ``output`` the WAV to write. ``seeds`` and ``fallback_seeds``
    are the project's (``quality.verdict.seed_order``), shifted by 1000 per ``retake``. The
    worker judges each take (``quality.judge``) with ``original``, ``carrier``, ``tag_text``
    and ``is_shout``; ``voice`` names the voice in ``SynthesizeParams.voices`` (its
    references, for the drift check), ``voice_peaks`` the treble-break check (off for the
    narrator). ``ref_sha`` and ``lora_sha`` are the hashes the key was made from: the worker
    refuses a file whose content differs (``stale_input``).

    On the host, path fields may be absolute or project-relative host paths; the session
    rewrites them into worker paths before sending.
    """

    id: str
    text: str
    output: str  # WAV to write, inside the project
    reference: str  # reference audio
    reference_text: str | None  # its transcript; None: timbre only
    seeds: tuple[int, ...]
    steps: int
    cfg: float
    lora: str | None = None  # LoRA folder, None: base model
    fallback_seeds: tuple[int, ...] = ()
    retake: int = 0
    original: str = ""  # "": the same as text
    carrier: str = ""
    tag_text: str = ""
    is_shout: bool = False
    voice: str = ""
    voice_peaks: bool = True
    ref_sha: str = ""
    lora_sha: str | None = None


@dataclass(frozen=True)
class Voice:
    """A voice's reference files, for the drift check (the centre of their embeddings).

    ``drift_max``: the voice's own bound (``quality.voice_bounds``; None: the fixed one), which
    holds only against the centre it was computed for, whose print is ``drift_centre``."""

    name: str
    references: tuple[str, ...]
    drift_max: float | None = None
    drift_centre: str = ""


@dataclass(frozen=True)
class Reference:
    """A reference file and the hash it was planned with."""

    path: str
    sha: str


@dataclass(frozen=True)
class SynthesizeParams:
    """``references``: every reference of the whole call (all its step groups), encoded
    at the first request: the reference encoder then never starts between two groups."""

    engine: EngineConfig
    takes: tuple[Take, ...]
    language: str = "en"
    voices: tuple[Voice, ...] = ()
    references: tuple[Reference, ...] = ()


@dataclass(frozen=True)
class TakeOutput:
    output: str
    duration_s: float
    sample_rate: int
    verdict: Verdict | None = None  # of the kept take, also stored next to it
    attempts: int = 0  # tries of the line
    tries: tuple[Verdict, ...] = ()  # the verdict of every try, in order
    tag_alone: bool = False  # a speech tag whose carrier never cut: spoken alone
    note: str = ""  # why a line stopped before its seeds were all tried (an error)
    already_made: bool = False  # found stored whole: nothing was made for it


@dataclass(frozen=True)
class TranscribeParams:
    files: tuple[str, ...]
    language: str | None = None
    word_timestamps: bool = True
    detect_language: bool = False  # also fill Transcript.language_probs


@dataclass(frozen=True)
class AlignItem:
    id: str
    audio: str
    text: str


@dataclass(frozen=True)
class AlignParams:
    items: tuple[AlignItem, ...]
    language: str | None = None


@dataclass(frozen=True)
class Alignment:
    words: tuple[Word, ...]


@dataclass(frozen=True)
class EmbedParams:
    files: tuple[str, ...]


@dataclass(frozen=True)
class Embedding:
    vector: tuple[float, ...]


# Seconds per level frame of ``CutAudio.levels`` (the end of a reference is judged on its
# last frame: the old tool's 20 ms).
LEVEL_FRAME = 0.02


@dataclass(frozen=True)
class CutItem:
    """A window of a recording (any format the worker reads), written as a mono float WAV.

    ``start`` and ``end`` in seconds (``end`` None: to the end); fades in seconds at either
    end. ``output`` must be inside the project.
    """

    id: str
    source: str
    output: str
    start: float = 0.0
    end: float | None = None
    fade_in: float = 0.0
    fade_out: float = 0.0


@dataclass(frozen=True)
class CutParams:
    items: tuple[CutItem, ...]


@dataclass(frozen=True)
class CutAudio:
    """What was written: its length, rate, the source's channel count, and the level of each
    ``frame`` seconds in dB, measured on the audio brought to the engine's reference
    loudness."""

    output: str
    seconds: float
    rate: int
    channels: int
    frame: float
    levels: tuple[float, ...]


@dataclass(frozen=True)
class ChapterMark:
    """A chapter of the book: its title and where it is, in milliseconds (``end`` excluded)."""

    title: str
    start_ms: int
    end_ms: int


@dataclass(frozen=True)
class MetaTag:
    """One metadata tag of the book (``title``, ``album``, ``artist``...)."""

    key: str
    value: str


@dataclass(frozen=True)
class EncodeItem:
    """A book: the chapter WAVs end to end, ``gap`` seconds of silence between two, encoded
    as one AAC m4b with its chapters, tags and cover. The whole is brought to ``loudness``
    LUFS (integrated, measured first), its sample peaks kept under ``peak`` dB minus 0.5 dB.

    ``output`` (written as given, any name: the muxer is named, not guessed from it) and
    ``work`` (a folder for the encoder's lists, removed afterwards) must be inside the
    project. ``language``: the ISO 639-2 code of the audio track ("" : none).
    """

    id: str
    inputs: tuple[str, ...]
    output: str
    work: str
    chapters: tuple[ChapterMark, ...]
    tags: tuple[MetaTag, ...] = ()
    cover: str | None = None
    language: str = ""
    gap: float = 2.0
    loudness: float = -16.0
    peak: float = -1.5
    bitrate_k: int = 96
    # The music's stereo book (skills/reference/music.md); their defaults give the mono book above.
    # ``rate`` 0: the first input's; ``gaps``: seconds at each boundary (empty: ``gap``
    # everywhere); ``input_channels``: each input's (empty: the book's); ``measure_inputs``:
    # the files whose loudness sets the gain, measured as the mono book would (empty: inputs).
    channels: int = 1
    rate: int = 0
    gaps: tuple[float, ...] = ()
    input_channels: tuple[int, ...] = ()
    measure_inputs: tuple[str, ...] = ()


@dataclass(frozen=True)
class EncodeParams:
    items: tuple[EncodeItem, ...]


@dataclass(frozen=True)
class Encoded:
    """What was written: its length, size, the loudness measured and the gain applied."""

    output: str
    seconds: float
    size: int
    measured_lufs: float
    gain_db: float


@dataclass(frozen=True)
class ProbeParams:
    megabytes: int = 256
    gpu: bool = True
    seconds: float = 0.0  # time spent "working" before the result, for checks


@dataclass(frozen=True)
class ProbeOutput:
    device: str
    allocated_mb: float


@dataclass(frozen=True)
class OpSpec:
    """How one op is carried: its params and result classes, where its items are, and
    whether it needs the GPU (``gpu`` False: the host runs it without the GPU lock, and the
    worker loads no model for it)."""

    name: str
    params: type
    result: type
    items_field: str | None  # None: the request is a single item
    key: Callable[[Any], str]
    gpu: bool = True

    def items(self, params: Any) -> tuple:
        if self.items_field is None:
            return (params,)
        return getattr(params, self.items_field)

    def with_items(self, params: Any, items: Sequence[Any]) -> Any:
        if self.items_field is None:
            return params
        return dataclasses.replace(params, **{self.items_field: tuple(items)})


def _by_id(item: Any) -> str:
    return item.id


def _self(item: Any) -> str:
    return item


OPS = {
    spec.name: spec
    for spec in (
        OpSpec("synthesize", SynthesizeParams, TakeOutput, "takes", _by_id),
        OpSpec("transcribe", TranscribeParams, Transcript, "files", _self),
        OpSpec("align_text", AlignParams, Alignment, "items", _by_id),
        OpSpec("embed", EmbedParams, Embedding, "files", _self),
        OpSpec("cut_audio", CutParams, CutAudio, "items", _by_id, gpu=False),
        OpSpec("encode_m4b", EncodeParams, Encoded, "items", _by_id, gpu=False),
        OpSpec("probe", ProbeParams, ProbeOutput, None, lambda _: "probe"),
    )
}


# -- music ops (lot M) --


@dataclass(frozen=True)
class MusicProbeItem:
    """A track file to probe: ``id`` is its track id (``t0012``), ``source`` the file."""

    id: str
    source: str


@dataclass(frozen=True)
class MusicProbeParams:
    items: tuple[MusicProbeItem, ...]


@dataclass(frozen=True)
class MusicProbed:
    """A track file's length in seconds, codec, rate and channels, and its tags ("": none)."""

    seconds: float
    codec: str
    rate: int
    channels: int
    title: str = ""
    album: str = ""


@dataclass(frozen=True)
class MusicDecodeItem:
    """A track file to decode: ``id`` is its track id, ``source`` the file, ``output`` the
    canonical decoding to write inside the project (FLAC, 48 kHz, stereo, 16-bit)."""

    id: str
    source: str
    output: str


@dataclass(frozen=True)
class MusicDecodeParams:
    items: tuple[MusicDecodeItem, ...]


@dataclass(frozen=True)
class MusicDecoded:
    """The decoding written: its format, its length in samples per channel, and the SHA-256
    of its samples (16-bit integers, interleaved, little-endian), never of the file's bytes."""

    output: str
    rate: int
    channels: int
    bits: int
    samples: int
    pcm_sha256: str


@dataclass(frozen=True)
class MusicRenderItem:
    """A chapter to mix: ``job`` is the text of its JSON job (``fullcast.music.jobs``), every
    path in it relative to the project root; ``output`` the file to write (a provisional name
    the host renames)."""

    id: str
    job: str
    output: str


@dataclass(frozen=True)
class MusicRenderParams:
    items: tuple[MusicRenderItem, ...]


@dataclass(frozen=True)
class RenderedCue:
    """A cue as rendered: its samples ``[start_sample, end_sample)`` in the mix, the sample of
    its track reached at its end (``track_to``), how far its chain was moved (``shift_s``), the
    transitions it took (``path``) and its constant gain in dB."""

    id: str
    kind: str
    chain: int
    track: str
    pcm_sha256: str
    start_sample: int
    end_sample: int
    track_to: int
    shift_s: float
    path: tuple[str, ...]
    gain_db: float
    # an ``ending_start`` cue only: the gain, in dB, on the mix's last sample of music
    end_gain_db: float | None = None


@dataclass(frozen=True)
class MusicRendered:
    """The mix written: its length in samples, where the voice starts in it, the music past
    the voice's end, its cues, the share of the voice under music, closed warning codes, the
    excerpts to listen to again (paths in the project) and the transitions whose sound
    differs from the one heard (``refused``)."""

    output: str
    samples: int
    voice_offset: int
    tail: int
    cues: tuple[RenderedCue, ...]
    coverage: float
    warnings: tuple[str, ...]
    relisten: tuple[str, ...]
    refused: tuple[str, ...] = ()


@dataclass(frozen=True)
class MusicKnown:
    """A fingerprint already computed (``build/music/fingerprints/<id>.npy``) of track ``id``."""

    id: str
    path: str


@dataclass(frozen=True)
class MusicFingerprintItem:
    """A file to fingerprint: ``id`` is its track id, ``source`` the file (in the project or
    outside it), ``output`` the ``.npy`` fingerprint to write inside the project."""

    id: str
    source: str
    output: str


@dataclass(frozen=True)
class MusicFingerprintParams:
    """``known``: fingerprints already computed, which each item is compared with, as with
    every earlier item of the request."""

    items: tuple[MusicFingerprintItem, ...]
    known: tuple[MusicKnown, ...] = ()


@dataclass(frozen=True)
class MusicMatch:
    """Another track sharing ``share`` of the smaller fingerprint's hashes at one offset:
    ``offset_s`` is where this file starts in the other."""

    other: str
    share: float
    offset_s: float


@dataclass(frozen=True)
class MusicChromaMatch:
    """Another track whose chroma over the first minute correlates by ``correlation`` with
    this one's (``build/music/fingerprints/<id>.chroma.npy``)."""

    other: str
    correlation: float


@dataclass(frozen=True)
class MusicFingerprinted:
    """The fingerprint written, its number of hashes, and the tracks it matches; and the
    tracks whose chroma over the first minute is close to its own."""

    output: str
    hashes: int
    matches: tuple[MusicMatch, ...]
    chroma_matches: tuple[MusicChromaMatch, ...] = ()


@dataclass(frozen=True)
class MusicRecognizeItem:
    """A media item's sound to search for tracks: ``id`` is the media item, ``source`` its sound
    (best without its voices), ``output`` the cues file to write
    (``build/music/sources/<source>/<media_item>.cues.json``)."""

    id: str
    source: str
    output: str


@dataclass(frozen=True)
class MusicRecognizeParams:
    """``known``: the fingerprints of the tracks to look for. ``tolerant``: also the tolerant
    pass (not written yet: the strict pass alone runs)."""

    items: tuple[MusicRecognizeItem, ...]
    known: tuple[MusicKnown, ...]
    tolerant: bool = False


@dataclass(frozen=True)
class MusicRecognized:
    """The cues file written and its number of passages."""

    output: str
    cues: int


@dataclass(frozen=True)
class MusicBeatsItem:
    """A track's decoding (``source``, in the project) whose beats and downbeats the beats
    model measures; ``output`` the beats file to write (``build/music/beats/<id>.json``);
    ``pcm_sha256`` the decoding's, written in the file, which it identifies."""

    id: str
    source: str
    output: str
    pcm_sha256: str = ""


@dataclass(frozen=True)
class MusicBeatsParams:
    items: tuple[MusicBeatsItem, ...]


@dataclass(frozen=True)
class MusicBeats:
    """The beats file written, its numbers of beats and downbeats, and its tempo (0: none)."""

    output: str
    beats: int
    downbeats: int
    bpm: float


@dataclass(frozen=True)
class MusicGridSpan:
    """A span of a hand-made grid (a sheet's ``grid``): beats at ``bpm`` from ``from_s`` to
    ``to_s``, a bar of ``beats_per_bar`` beats starting at ``downbeat_s``."""

    from_s: float
    to_s: float
    bpm: float
    downbeat_s: float
    beats_per_bar: int


@dataclass(frozen=True)
class MusicAnalyzeItem:
    """A track's decoding to analyse (``source``, whose samples must have ``pcm_sha256``);
    ``output`` the analysis to write under ``build/music/analysis/``. The beats come from
    ``grid`` when it is given (mode ``manual``), else from the beats file ``beats`` when it
    holds beats (``full``), else from a fallback without downbeats (``degraded``).
    ``structure``: the structure file of the structure model (``music_structure``); when it
    holds beats and downbeats they are the analysis's (``full``, unless ``grid`` is given), and
    its segments are written in the analysis, their bounds put on the analysis's downbeats."""

    id: str
    source: str
    pcm_sha256: str
    output: str
    beats: str = ""
    grid: tuple[MusicGridSpan, ...] = ()
    structure: str = ""


@dataclass(frozen=True)
class MusicAnalyzeParams:
    items: tuple[MusicAnalyzeItem, ...]


@dataclass(frozen=True)
class MusicAnalyzed:
    """The analysis written, where its beats came from (``mode``), its tempo, and its numbers
    of sections, silences and repeats; ``uniform``: no strong moment to place."""

    output: str
    mode: str
    bpm: float
    sections: int
    silences: int
    repeats: int
    uniform: bool


@dataclass(frozen=True)
class MusicStructureItem:
    """A track's decoding (``source``, in the project) whose beats, downbeats and labelled
    segments the structure model measures; ``output`` the structure file to write
    (``build/music/structure/<id>.json``), which carries ``pcm_sha256``."""

    id: str
    source: str
    output: str
    pcm_sha256: str


@dataclass(frozen=True)
class MusicStructureParams:
    items: tuple[MusicStructureItem, ...]


@dataclass(frozen=True)
class MusicStructured:
    """The structure file written, its tempo, and its numbers of beats, downbeats and
    segments."""

    output: str
    bpm: float
    beats: int
    downbeats: int
    segments: int


OPS.update(
    {
        spec.name: spec
        for spec in (
            OpSpec("music_probe", MusicProbeParams, MusicProbed, "items", _by_id, gpu=False),
            OpSpec("music_decode", MusicDecodeParams, MusicDecoded, "items", _by_id, gpu=False),
            OpSpec("music_render", MusicRenderParams, MusicRendered, "items", _by_id, gpu=False),
            OpSpec(
                "music_fingerprint",
                MusicFingerprintParams,
                MusicFingerprinted,
                "items",
                _by_id,
                gpu=False,
            ),
            OpSpec(
                "music_recognize", MusicRecognizeParams, MusicRecognized, "items", _by_id, gpu=False
            ),
            OpSpec("music_beats", MusicBeatsParams, MusicBeats, "items", _by_id),
            OpSpec("music_analyze", MusicAnalyzeParams, MusicAnalyzed, "items", _by_id, gpu=False),
            OpSpec("music_structure", MusicStructureParams, MusicStructured, "items", _by_id),
        )
    }
)


@dataclass(frozen=True)
class MusicCandidatesItem:
    """A track to propose transitions for: ``spec`` is the text of a JSON object ``{track,
    decoded, pcm_sha256, analysis, forbidden_arrivals, forward_only, taken, kept_loops}``
    (``decoded`` relative to the project root; ``analysis`` the content of its analysis file)."""

    id: str
    spec: str


@dataclass(frozen=True)
class MusicCandidatesParams:
    items: tuple[MusicCandidatesItem, ...]


@dataclass(frozen=True)
class MusicCandidate:
    """A transition the structure of a track suggests, in samples of its decoding: what it
    is, its fade, the generator it comes from and the facts shown at listening."""

    kind: str
    from_sample: int | None
    to_sample: int | None
    fade_samples: int
    shape: str
    origin: str
    to_ending: bool = False
    pre_roll: int = 576
    bars: int | None = None
    on_articulation: bool = False
    grid: str = "none"
    silence_after_s: float | None = None


@dataclass(frozen=True)
class MusicCandidates:
    candidates: tuple[MusicCandidate, ...]


OPS.update(
    {
        "music_candidates": OpSpec(
            "music_candidates", MusicCandidatesParams, MusicCandidates, "items", _by_id, gpu=False
        )
    }
)


@dataclass(frozen=True)
class MusicSpliceItem:
    """A transition's listening sound, a passage of a track, or the check of a kept transition:
    ``spec`` is the JSON text of the work (``fullcast.music.proofs``), every path in it relative
    to the project root; ``output`` the sound to write ("" for a check)."""

    id: str
    spec: str
    output: str = ""


@dataclass(frozen=True)
class MusicSpliceParams:
    items: tuple[MusicSpliceItem, ...]


@dataclass(frozen=True)
class MusicSpliced:
    """The sound written or made again: its samples per channel, the SHA-256 of its samples, the
    place of each splice in it; for a check, ``how`` (``same``, ``rounding``, ``tolerance`` or
    ``failed``), the largest difference in 16-bit units and the residual in dB when measured."""

    output: str
    samples: int
    pcm_sha256: str
    splices: tuple[int, ...] = ()
    how: str = ""
    max_diff: int = 0
    residual_db: float | None = None


_SPLICE = OpSpec("music_splice", MusicSpliceParams, MusicSpliced, "items", _by_id, gpu=False)
OPS.update({"music_splice": _SPLICE})


@dataclass(frozen=True)
class MusicVocalsItem:
    """A track (``mix``, its decoding) and its voice as ``separate`` wrote it (``voice``),
    both inside the project; ``id`` is the track."""

    id: str
    mix: str
    voice: str


@dataclass(frozen=True)
class MusicVocalsParams:
    items: tuple[MusicVocalsItem, ...]


@dataclass(frozen=True)
class MusicSpan:
    """A run of a track, in seconds."""

    start: float
    end: float


@dataclass(frozen=True)
class MusicVocals:
    """The seconds measured, the share of them that is sung, and the runs that are not."""

    seconds: float
    voice_share: float
    vocal_free: tuple[MusicSpan, ...] = ()


@dataclass(frozen=True)
class MusicExcerptItem:
    """The passage ``start``-``end`` (seconds) of ``source``, written as FLAC at ``output``
    (inside the project)."""

    id: str
    source: str
    output: str
    start: float
    end: float


@dataclass(frozen=True)
class MusicExcerptParams:
    items: tuple[MusicExcerptItem, ...]


@dataclass(frozen=True)
class MusicExcerpt:
    output: str
    seconds: float


OPS.update(
    {
        spec.name: spec
        for spec in (
            OpSpec("music_vocals", MusicVocalsParams, MusicVocals, "items", _by_id, gpu=False),
            OpSpec("music_excerpt", MusicExcerptParams, MusicExcerpt, "items", _by_id, gpu=False),
        )
    }
)


@dataclass(frozen=True)
class MusicHintsItem:
    """A track to measure: ``source`` its decoding, whose samples must still have
    ``pcm_sha256``; ``chroma`` that of its first minute, "" without one. Both are inside the
    project; ``id`` is the track."""

    id: str
    source: str
    pcm_sha256: str
    chroma: str = ""


@dataclass(frozen=True)
class MusicHintsParams:
    """``known``: the chromas of the other tracks, to compare with."""

    items: tuple[MusicHintsItem, ...]
    known: tuple[MusicKnown, ...] = ()


@dataclass(frozen=True)
class MusicHinted:
    """The integrated loudness (``lufs``, None for silence), the attacks per second, and the
    tracks whose chroma is close (``twins``, None when the track has no chroma)."""

    attacks_per_s: float
    lufs: float | None = None
    twins: tuple[MusicChromaMatch, ...] | None = None


_HINTS = OpSpec("music_hints", MusicHintsParams, MusicHinted, "items", _by_id, gpu=False)
OPS.update({"music_hints": _HINTS})


@dataclass(frozen=True)
class MusicInstrumentsItem:
    """A track the instruments model hears: ``source`` its decoding, whose samples must still
    have ``pcm_sha256``; ``output`` the file to write (``build/music/prints/<id>.json``) and
    ``prints`` that of its windows' prints (``.npy``). All in the project."""

    id: str
    source: str
    pcm_sha256: str
    output: str
    prints: str


@dataclass(frozen=True)
class MusicInstrumentsParams:
    items: tuple[MusicInstrumentsItem, ...]


@dataclass(frozen=True)
class MusicInstrumented:
    """The number of windows of the track that were heard (0: silent or too short)."""

    windows: int


_INSTRUMENTS = OpSpec(
    "music_instruments", MusicInstrumentsParams, MusicInstrumented, "items", _by_id
)
OPS.update({"music_instruments": _INSTRUMENTS})


@dataclass(frozen=True)
class MusicVariantsItem:
    """A track whose melody is sought in others: ``source`` its decoding, whose samples must
    still have ``pcm_sha256`` when it is read; ``melody`` the file that keeps its melody
    (``build/music/melody/<id>.npy``). Both in the project; ``id`` is the track."""

    id: str
    source: str
    pcm_sha256: str
    melody: str


@dataclass(frozen=True)
class MusicVariantsParams:
    """``known``: the melodies already kept of the other tracks."""

    items: tuple[MusicVariantsItem, ...]
    known: tuple[MusicKnown, ...] = ()


@dataclass(frozen=True)
class MusicVariant:
    """Track ``other`` holds the melody: ``score`` the share of the less covered of the two
    tracks, ``transposition`` how many semitones (-5 to 6) ``other`` is above this one,
    ``at_s`` and ``other_at_s`` where the longest common passage starts in each."""

    other: str
    score: float
    transposition: int
    at_s: float
    other_at_s: float


@dataclass(frozen=True)
class MusicVaried:
    matches: tuple[MusicVariant, ...] = ()


_VARIANTS = OpSpec("music_variants", MusicVariantsParams, MusicVaried, "items", _by_id, gpu=False)
OPS.update({"music_variants": _VARIANTS})


@dataclass(frozen=True)
class MusicMoodRef:
    """Window ``window`` (from 0) of ``track``, heard under a scene of the source: the weight
    of each group of emotions."""

    track: str
    window: int
    weights: tuple[float, ...]


@dataclass(frozen=True)
class MusicMoodsItem:
    """A track whose windows are judged: ``prints`` the ``.npy`` of their prints, in the
    project; ``id`` is the track."""

    id: str
    prints: str


@dataclass(frozen=True)
class MusicMoodsParams:
    """``known``: the prints of every track, the items' too: they are centred together, and
    hold the ``references``."""

    items: tuple[MusicMoodsItem, ...]
    known: tuple[MusicKnown, ...]
    references: tuple[MusicMoodRef, ...]


@dataclass(frozen=True)
class MusicMooded:
    """The weights of the groups of emotions for each window of the track."""

    weights: tuple[tuple[float, ...], ...]


_MOODS = OpSpec("music_moods", MusicMoodsParams, MusicMooded, "items", _by_id, gpu=False)
OPS.update({"music_moods": _MOODS})


# -- media ops (lot V) --


@dataclass(frozen=True)
class MediaProbeParams:
    files: tuple[str, ...]


@dataclass(frozen=True)
class MediaTrack:
    """One track of a media file. ``kind``: ``audio``, ``subtitle``, ``video`` or ``other``;
    ``index`` its rank in the file; ``title`` the track's own title ("" when it has none)."""

    index: int
    kind: str
    codec: str
    language: str
    title: str
    channels: int
    seconds: float


@dataclass(frozen=True)
class MediaProbe:
    """The tracks of a media file, its length, and the start and end of each of its chapters in
    seconds. Never the file's own title, tags or chapter names: there is no field for them."""

    seconds: float
    tracks: tuple[MediaTrack, ...]
    chapters: tuple[tuple[float, ...], ...] = ()


@dataclass(frozen=True)
class ExtractItem:
    """Track ``stream`` of ``source`` written to ``output`` (inside the project): an audio
    track as FLAC at its own rate, a subtitle track (``kind`` ``subtitle``) in its own format.
    With ``start`` and ``end`` (seconds), only that window of an audio track is written."""

    id: str
    source: str
    stream: int
    kind: str
    output: str
    start: float | None = None
    end: float | None = None


@dataclass(frozen=True)
class MediaExtractParams:
    items: tuple[ExtractItem, ...]


@dataclass(frozen=True)
class Extracted:
    """What was written; ``seconds``, ``rate`` and ``channels`` are zeros for a subtitle."""

    output: str
    seconds: float
    rate: int
    channels: int


# Seconds per level frame of ``Assembled.levels``.
SLICE_LEVEL_FRAME = 0.1


@dataclass(frozen=True)
class AssembleItem:
    """Slices of one recording joined into ``output`` (FLAC, inside the project), with a
    linear crossfade where two overlap. ``starts``: where each slice begins, in seconds, on
    the same clock; the output begins with the first. ``mono``: the channels averaged."""

    id: str
    slices: tuple[str, ...]
    starts: tuple[float, ...]
    output: str
    mono: bool = False


@dataclass(frozen=True)
class MediaAssembleParams:
    items: tuple[AssembleItem, ...]


@dataclass(frozen=True)
class Assembled:
    """What was written, and the level in dB of each ``frame`` seconds (channels averaged)."""

    output: str
    seconds: float
    rate: int
    channels: int
    frame: float
    levels: tuple[float, ...]


OPS.update(
    {
        spec.name: spec
        for spec in (
            OpSpec("media_probe", MediaProbeParams, MediaProbe, "files", _self, gpu=False),
            OpSpec("media_extract", MediaExtractParams, Extracted, "items", _by_id, gpu=False),
            OpSpec("media_assemble", MediaAssembleParams, Assembled, "items", _by_id, gpu=False),
        )
    }
)

# ``model_unavailable``: the engine image knows a model the request needs but cannot provide it
# (not in the model cache and not downloadable, or a file that is not the pinned one); the
# message is the registry's line, which says what to do.
ERROR_CODES = (*ERROR_CODES, "model_unavailable")

# The separators ``separate`` knows: the default, then the optional one.
SEPARATORS = ("htdemucs", "roformer")
# The rate both separators take and give back (a definition of format, not a setting).
SEPARATOR_RATE = 44100


@dataclass(frozen=True)
class SeparateItem:
    """The window ``start``-``end`` (seconds) of ``source``, split into a voice written to
    ``voice`` (FLAC, one channel) and a rest written to ``rest`` (FLAC, two channels), both at
    ``SEPARATOR_RATE`` and inside the project."""

    id: str
    source: str
    start: float
    end: float
    voice: str
    rest: str


@dataclass(frozen=True)
class SeparateParams:
    """``separator``: one of ``SEPARATORS``; no default here (the host's setting chooses)."""

    items: tuple[SeparateItem, ...]
    separator: str


@dataclass(frozen=True)
class Separated:
    """What was written, its length, and the RMS levels in dB of the window read (``mix``), of
    the voice and of the rest. ``limited``: among ``mix``, ``voice`` and ``rest``, what went
    over full scale (clipped, or brought down by the separator) for this window."""

    voice: str
    rest: str
    seconds: float
    rate: int
    mix_db: float
    voice_db: float
    rest_db: float
    limited: tuple[str, ...] = ()


@dataclass(frozen=True)
class TranscribeSlice:
    """The window ``start``-``end`` (seconds) of ``audio``, its timed words written as JSON to
    ``output`` (inside the project), on the clock of ``audio``."""

    id: str
    audio: str
    start: float
    end: float
    output: str


@dataclass(frozen=True)
class MediaTranscribeParams:
    """``detect_language``: also give the probability of ``language`` for each slice."""

    items: tuple[TranscribeSlice, ...]
    language: str
    detect_language: bool = False


@dataclass(frozen=True)
class TranscribedSlice:
    """What was written and how many words; ``language_probability`` only when asked."""

    output: str
    words: int
    language_probability: float | None = None


OPS.update(
    {
        spec.name: spec
        for spec in (
            OpSpec("separate", SeparateParams, Separated, "items", _by_id),
            OpSpec("media_transcribe", MediaTranscribeParams, TranscribedSlice, "items", _by_id),
        )
    }
)


@dataclass(frozen=True)
class ClipWindow:
    """A window of a voice track, in seconds; ``id``: the unit it comes from; ``text``: the
    text of a ``dub_text`` track for it, to check against the words heard ("" when none)."""

    id: str
    start: float
    end: float
    text: str = ""


@dataclass(frozen=True)
class ClipBatch:
    """Windows of ``audio`` cut into clips written to ``clips_dir`` (``<start in hundredths of
    a second, 7 digits>.wav``), their voice prints added to ``embeddings`` (``.npz``); clip ids
    are ``<prefix>_<start in hundredths>`` (``prefix``: ``<source>_<code>``)."""

    id: str
    audio: str
    prefix: str
    windows: tuple[ClipWindow, ...]
    clips_dir: str
    embeddings: str


@dataclass(frozen=True)
class MediaClipsParams:
    """``lead`` and ``tail``: seconds kept before the first word and after the last;
    ``window_seconds`` and ``window_hop``: the sliding windows of a clip's voice prints; an
    edge word nearer than ``edge_word`` seconds to the cut, or under ``edge_prob``, is dropped.
    No defaults: the host fills them from its settings."""

    items: tuple[ClipBatch, ...]
    language: str
    lead: float
    tail: float
    window_seconds: float
    window_hop: float
    edge_word: float
    edge_prob: float


@dataclass(frozen=True)
class ClipMade:
    """One clip written: its file, size and SHA-256, where it starts on the track, what it
    kept before its first word and after its last, its measures, the agreement of its two
    transcriptions and the probability of the language asked. ``text_source``: ``dub_text``
    when the window's text matched the words heard, else ``heard``."""

    id: str
    unit: str
    file: str
    bytes: int
    sha256: str
    start: float
    seconds: float
    lead: float
    tail: float
    edge_db: float
    db: float
    f0: float
    f0_high: float
    voiced: float
    centroid: float
    flatness: float
    clipping: float
    floor_db: float
    word_prob_min: float
    agreement: float
    lang_prob: float
    text_source: str
    text: str
    heard: str


@dataclass(frozen=True)
class ClipsMade:
    """The clips of one batch; ``empty``: the units where no word was heard."""

    clips: tuple[ClipMade, ...]
    empty: tuple[str, ...]


OPS.update({"media_clips": OpSpec("media_clips", MediaClipsParams, ClipsMade, "items", _by_id)})


@dataclass(frozen=True)
class VoiceClip:
    """One clip of a row: its voice prints are ``<id>`` and ``<id>#w`` in ``embeddings``
    (``.npz``); ``media_item`` is ``<source>:<code>``; ``db``, ``f0`` (0: nothing voiced) and
    ``centroid`` are its measures from ``media_clips``."""

    id: str
    embeddings: str
    media_item: str
    db: float
    f0: float
    centroid: float


@dataclass(frozen=True)
class VoicesItem:
    """``mode``: ``row`` (served) or ``groups`` (refused ``bad_request`` for now). In mode
    ``row``: the clips of one row, measured against their centre; the table is
    written to ``output`` (``row.tsv``) and the centres to ``centre`` (``centre.json``).
    ``known``, ``link``, ``loose``, ``loose_link``, ``min_group_units`` and ``centre_link``
    serve mode ``groups`` only; a ``link``, ``loose_link``, ``min_group_units`` or
    ``centre_link`` of 0 means "not used", never a default threshold."""

    id: str
    mode: str
    clips: tuple[VoiceClip, ...]
    output: str
    centre: str = ""
    known: str = ""
    link: float = 0.0
    loose: tuple[VoiceClip, ...] = ()
    loose_link: float = 0.0
    min_group_units: int = 0
    centre_link: float = 0.0


@dataclass(frozen=True)
class MediaVoicesParams:
    """Distances over which a clip is flagged ``other_voice`` (its worst window) or
    ``far_from_centre`` (the whole clip); ``centre_drop``: the share of the clips left out of
    the second pass of the centre. No defaults: the host fills them from its settings."""

    items: tuple[VoicesItem, ...]
    other_voice: float
    far_from_centre: float
    centre_drop: float


@dataclass(frozen=True)
class VoicesDone:
    """What was written and how many clips (and groups, in mode ``groups``) it holds."""

    output: str
    clips: int
    groups: int = 0


_VOICES = OpSpec("media_voices", MediaVoicesParams, VoicesDone, "items", _by_id, gpu=False)
OPS.update({"media_voices": _VOICES})


@dataclass(frozen=True)
class RecordingMediaItem:
    """One measured media item: ``media_item`` is ``<source>:<code>``, ``spectrum`` its
    ``spectrum.json``."""

    media_item: str
    spectrum: str


@dataclass(frozen=True)
class RecordingsItem:
    """Mode ``measure``: the voice track ``audio`` of one media item measured into ``output``
    (``spectrum.json``), ``digest`` naming that track. Mode ``group``: the measured
    ``media_items`` of one source grouped into ``output`` (``recordings.json``), ``digest`` naming
    what the grouping was made from."""

    id: str
    mode: str
    output: str
    audio: str = ""
    digest: str = ""
    media_items: tuple[RecordingMediaItem, ...] = ()


@dataclass(frozen=True)
class MediaRecordingsParams:
    """No defaults: the host fills them from ``[recordings]`` (``worker.media_recordings``)."""

    items: tuple[RecordingsItem, ...]
    parts: int
    min_part_seconds: float
    link_db: float
    floor_weight: float
    join_db: float
    join_floor_db: float


@dataclass(frozen=True)
class RecordingsDone:
    """What was written, how many parts it holds and, in mode ``group``, how many recordings."""

    output: str
    parts: int
    recordings: int = 0


_RECORDINGS = OpSpec(
    "media_recordings", MediaRecordingsParams, RecordingsDone, "items", _by_id, gpu=False
)
OPS.update({"media_recordings": _RECORDINGS})


@dataclass(frozen=True)
class JoinPart:
    """One part of a composite reference: ``source`` (any format the worker reads) and
    ``gap``, the seconds of digital silence after it (0.0 for the last part: not a
    threshold)."""

    source: str
    gap: float = 0.0


@dataclass(frozen=True)
class JoinItem:
    """Parts joined in their order, with their gaps, into ``output`` (a mono float WAV, the
    format of ``cut_audio``, inside the project)."""

    id: str
    parts: tuple[JoinPart, ...]
    output: str


@dataclass(frozen=True)
class MediaJoinParams:
    items: tuple[JoinItem, ...]


_JOIN = OpSpec("media_join", MediaJoinParams, CutAudio, "items", _by_id, gpu=False)
OPS.update({"media_join": _JOIN})


@dataclass(frozen=True)
class MusicAlignItem:
    """An edit a source seems to make with a track, to be measured on the media item: ``spec`` is
    the text of a JSON object ``{track, media_item, kind, at_s, until_s, from, to}`` (``track``
    the object of ``candidates.track_spec``; ``media_item`` the media item's track without voices,
    relative to the project root; times in seconds, ``from`` None for an entry)."""

    id: str
    spec: str


@dataclass(frozen=True)
class MusicAlignParams:
    items: tuple[MusicAlignItem, ...]


@dataclass(frozen=True)
class MusicAligned:
    """The edit measured on the media item: ``confirmed`` when the media item proves it; ``score_a``
    and ``score_b`` how much more the media item sounds like the measured points than like the
    track going on, before and after the change; ``quality`` the worse likeness of the two
    sides; ``ambiguous`` when the sides align but the proof fails (a repeated section taken
    for a jump); the points in samples of the decoding (``from_sample`` None for an entry);
    ``candidates`` zero or one candidate for the register."""

    confirmed: bool
    score_a: float
    score_b: float
    from_sample: int | None
    to_sample: int | None
    ambiguous: bool = False
    candidates: tuple[MusicCandidate, ...] = ()
    quality: float = 0.0
    at_s: float = 0.0


OPS.update(
    {
        "music_align": OpSpec(
            "music_align", MusicAlignParams, MusicAligned, "items", _by_id, gpu=False
        )
    }  # fmt: skip
)


# ``base_changed``: a training asked to resume on another base model than the one its run was
# started on (the state of a run is never resumed on another base).
ERROR_CODES = (*ERROR_CODES, "base_changed")


@dataclass(frozen=True)
class TrainSettings:
    """One LoRA training run: ``rank`` and ``alpha`` of the LoRA, ``learning_rate``, ``steps``
    (the whole run, never lowered to make a slice), ``batch`` and ``accumulation`` (the batch
    of one step is their product), a kept point every ``save_every`` steps, the last ``keep``
    points kept, and ``stop_seconds``, how long a stop asked waits for the trainer to save and
    exit before it is killed; ``warmup``: the steps over which the learning rate ramps up;
    ``workers``: the trainer's data loader processes. No defaults: the host fills them from
    its settings."""

    rank: int
    alpha: int
    learning_rate: float
    steps: int
    batch: int
    accumulation: int
    save_every: int
    keep: int
    stop_seconds: float
    warmup: int
    workers: int


@dataclass(frozen=True)
class TrainMark:
    """A step at which the host wants a result: not a unit of work. ``run``: the run's folder
    (inside the project, writable); ``dataset``: the training set's folder (``train.jsonl``,
    ``val.jsonl``)."""

    id: str
    run: str
    dataset: str
    step: int


@dataclass(frozen=True)
class MediaTrainLoraParams:
    """Every mark has the same ``run`` and ``dataset``, and their steps grow."""

    items: tuple[TrainMark, ...]
    settings: TrainSettings


@dataclass(frozen=True)
class TrainProgress:
    """Where the training stands when a mark is reached: the last ``step`` read in its log and
    its ``loss`` (``loss/diff``), the steps of the kept points present (``saved``), the last
    validation read, whether the training went to its end (``finished``), and the revision of
    the base model (``base_revision``)."""

    step: int
    loss: float | None = None
    saved: tuple[int, ...] = ()
    validation_step: int | None = None
    validation_loss: float | None = None
    finished: bool = False
    base_revision: str = ""


_TRAIN_LORA = OpSpec("media_train_lora", MediaTrainLoraParams, TrainProgress, "items", _by_id)
OPS.update({"media_train_lora": _TRAIN_LORA})


@dataclass(frozen=True)
class EmotionItem:
    """One clip to score: ``audio`` is read in place."""

    id: str
    audio: str


@dataclass(frozen=True)
class MediaEmotionParams:
    items: tuple[EmotionItem, ...]


@dataclass(frozen=True)
class EmotionScores:
    """The probabilities of the emotion model for one clip, ``scores[i]`` for ``labels[i]``."""

    labels: tuple[str, ...]
    scores: tuple[float, ...]


_EMOTION = OpSpec("media_emotion", MediaEmotionParams, EmotionScores, "items", _by_id)
OPS.update({"media_emotion": _EMOTION})


# -- forced word probabilities (task G2) --


@dataclass(frozen=True)
class ForceItem:
    """A kept take (``audio``) and the texts to impose on it (``readings``)."""

    id: str
    audio: str
    readings: tuple[str, ...]


@dataclass(frozen=True)
class ForceParams:
    items: tuple[ForceItem, ...]
    language: str


@dataclass(frozen=True)
class ForcedToken:
    """One of Whisper's words of an imposed text, with its probability given the sound."""

    text: str
    probability: float


@dataclass(frozen=True)
class ForcedText:
    text: str
    words: tuple[ForcedToken, ...] = ()


@dataclass(frozen=True)
class ForcedWords:
    """Per reading of a ``ForceItem``, in its order (``quality.forced``)."""

    readings: tuple[ForcedText, ...] = ()


OPS.update({"force_words": OpSpec("force_words", ForceParams, ForcedWords, "items", _by_id)})


# -- the phonemes heard --


@dataclass(frozen=True)
class PhonemeItem:
    """A sound (``audio``) to hear the phonemes of."""

    id: str
    audio: str


@dataclass(frozen=True)
class PhonemeParams:
    items: tuple[PhonemeItem, ...]


@dataclass(frozen=True)
class PhonemesHeard:
    """The phonemes heard in the sound of a ``PhonemeItem``, in order (``quality.phonemes``)."""

    phonemes: tuple[Phoneme, ...] = ()


OPS.update({"phonemes": OpSpec("phonemes", PhonemeParams, PhonemesHeard, "items", _by_id)})


# -- the voice distances of kept takes --


@dataclass(frozen=True)
class DistanceItem:
    """A kept take (``audio``) to compare with the references of its ``voice``."""

    id: str
    audio: str
    voice: str


@dataclass(frozen=True)
class DistanceParams:
    """``voices``: the references of each voice of the items, as in ``SynthesizeParams``;
    ``batch_voice_windows``: as in ``EngineConfig``."""

    items: tuple[DistanceItem, ...]
    voices: tuple[Voice, ...]
    batch_voice_windows: bool = False


@dataclass(frozen=True)
class VoiceMeasured:
    """The distances of a ``DistanceItem``; None for a take too short to measure."""

    distances: VoiceDistances | None = None


_DISTANCES = OpSpec("voice_distances", DistanceParams, VoiceMeasured, "items", _by_id)
OPS.update({"voice_distances": _DISTANCES})
