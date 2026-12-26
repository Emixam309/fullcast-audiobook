"""The one stand-in worker session of the media commands and their end-to-end tests.

``FakeMediaSession`` extends the session of ``cast add`` (``cut_audio``, ``transcribe``,
``embed``) with the media ops. A media item file is the JSON description of the media item
(``media_builder.media_item_description``, ``audiobook_description`` with its ``chapters``); a
track extracted with a window is that part of the sound, on its own clock. A sound is the JSON
description of ``fake_cast_session.write_recording``. Each later task adds its methods here, and
nowhere else.

``install(monkeypatch, **options)`` puts a ``MediaSessions`` factory in place of
``fullcast.casting.prepare.default_session`` and makes entering a real ``WorkerSession`` fail
the test. Options: ``failing``, names of media item files whose tracks cannot be read (the error
cites the file's path, as the real worker's would); ``start_error``, the worker does not start;
``unmountable``, folders the container cannot mount: a session given a path under one of them
does not start; ``stop_after=N``, ``StopRequested`` once N items of the media ops have been
given, across every session of the factory; ``item_errors={(<op>, <item id>): (<code>,
<text>)}``, that item fails with that code and text; ``refuse={<op>: (<code>, <text>)}``, the
whole request is refused (``WorkerRequestError`` of that code, the text in ``details``);
``rest_db``, the level of the rest of every separated slice; ``limited``, ids of separated
slices given back as gone over full scale; ``short_slices``, ids of separated slices that come
out half as long as their window (the next slice no longer overlaps them);
``language_probability``, the probability of the language each transcribed slice gives when
asked (and the ``lang_prob`` of every clip); ``measures={<clip id>: {<field>: value}}``, the
measures of a clip ``media_clips`` gives in place of those drawn from its sound;
``vectors={<clip id>: (x, y)}``, the voice print ``media_voices`` takes for a clip in place of
the ``VECTORS`` of its longest voice; ``voice_vectors={<voice>: vector}``, the print of a
voice of the sounds, over ``VECTORS``; ``emotions={<clip id>: (neu, ang, hap, sad)}``, the
scores ``media_emotion`` gives a clip (``EMOTION_SCORES`` otherwise). In mode ``groups``,
``media_voices`` puts each clip in the first group whose first print is under ``link`` from
its own (in request order), attaches each loose clip to the first such group, and lists the
two known centres closest to each group.
``media_recordings`` measures a sound by the recording its description names per span
(``recordings``: ``[[start, end, name], ...]``, "A" elsewhere), one made-up spectrum per name
(``A``, ``B``, ``C``), and groups the measures with the worker's own rule.
``media_train_lora``: ``launches``, the launches to write
in ``launches.json`` (default: one more each request, ``start`` then ``latest``);
``base_changed``, the factory's first training request is refused ``base_changed``;
``loss``, the loss of every mark (None: unknown); ``base_revision``. ``synthesize`` (the
LoRA comparison): ``take_scores``, ``take_heard`` and ``take_vectors``, keyed by
``(<variant label>, <seed>)`` or by the variant label alone (``base`` or the LoRA folder's
name), give a take's verdict score (default 0.9), the words heard (default: its text) and the
voice print ``embed`` gives for it (default ``reference_vector``, also the print of any other
file); ``item_errors`` also takes ``("synthesize", "<label>/<seed>")``.

``speech(seconds, every)``: a sound with a short sentence every ``every`` seconds.
"""

from __future__ import annotations

import hashlib
import json
import math
import wave
from contextlib import contextmanager
from pathlib import Path

from fake_cast_session import VECTORS, FakeSession
from fullcast.casting import prepare
from fullcast.session import (
    ItemResult,
    StopRequested,
    WorkerRequestError,
    WorkerSession,
    WorkerStartError,
)
from fullcast.worker.media_files import unjoinable
from fullcast.worker.media_math import join_faults
from fullcast.worker.media_recordings import group_parts, part_count
from fullcast.worker.protocol import (
    LEVEL_FRAME,
    SEPARATOR_RATE,
    SLICE_LEVEL_FRAME,
    Assembled,
    ClipMade,
    ClipsMade,
    CutAudio,
    EmotionScores,
    Extracted,
    MediaProbe,
    MediaTrack,
    RecordingsDone,
    Separated,
    TrainProgress,
    TranscribedSlice,
    VoicesDone,
)

LOUD, QUIET = -18.0, -70.0
MIX_DB, VOICE_DB, REST_DB = -20.0, -21.0, -27.0
SOURCE_RATE = 48000
EMOTION_LABELS = ("neu", "ang", "hap", "sad")
EMOTION_SCORES = (0.7, 0.1, 0.1, 0.1)


def speech(seconds: float, every: float = 10.0, *, said: str = "we ride at dawn") -> dict:
    """A sound of ``seconds`` with ``said`` spoken every ``every`` seconds (from 1 s)."""
    words, loud, t = [], [], 1.0
    while t + 2.0 < seconds:
        start = t
        for token in said.split():
            words.append([" " + token, round(t, 3), round(t + 0.3, 3)])
            t += 0.35
        loud.append([round(start, 3), round(t, 3)])
        t = start + every
    return {"seconds": seconds, "words": words, "loud": loud, "voices": [[0.0, seconds, "A"]]}


def _window(sound: dict, start: float, end: float) -> dict:
    """The part ``start``-``end`` of a sound, on its own clock (from 0)."""
    end = min(end, sound["seconds"])

    def spans(rows):
        return [[round(max(a, start) - start, 3), round(min(b, end) - start, 3), *rest]
                for a, b, *rest in rows if b > start and a < end]  # fmt: skip

    words = [
        [text, round(a - start, 3), round(b - start, 3)]
        for text, a, b in sound["words"]
        if a >= start and b <= end
    ]
    return {
        "seconds": round(end - start, 3),
        "words": words,
        "loud": spans(sound.get("loud", [])),
        "voices": spans(sound.get("voices", [])),
    }


def _levels(sound: dict) -> tuple[float, ...]:
    count = max(1, round(sound["seconds"] / SLICE_LEVEL_FRAME))
    levels = []
    for n in range(count):
        t = (n + 0.5) * SLICE_LEVEL_FRAME
        levels.append(LOUD if any(a <= t < b for a, b, *_ in sound["loud"]) else QUIET)
    return tuple(levels)


class FakeMediaSession(FakeSession):
    def __init__(
        self,
        project,
        volume,
        outside=(),
        *,
        failing=(),
        start_error=False,
        unmountable=(),
        stop_after=None,
        item_errors=None,
        refuse=None,
        rest_db=None,
        limited=(),
        short_slices=(),
        language_probability=0.95,
        measures=None,
        vectors=None,
        voice_vectors=None,
        emotions=None,
        owner=None,
        launches=None,
        base_changed=False,
        loss=0.5,
        base_revision="rev-1",
        take_scores=None,
        take_heard=None,
        take_vectors=None,
        reference_vector=(1.0, 0.0),
    ):
        super().__init__(project, volume, outside)
        self.project = project
        self.failing = set(failing)
        self.start_error = start_error
        self.unmountable = [Path(folder).resolve() for folder in unmountable]
        self.stop_after = stop_after
        self.item_errors = dict(item_errors or {})
        self.refuse = dict(refuse or {})
        self.rest_db = rest_db
        self.limited = set(limited)
        self.short_slices = set(short_slices)
        self.language_probability = language_probability
        self.measures = dict(measures or {})
        self.vectors = dict(vectors or {})
        self.voice_vectors = {**VECTORS, **(voice_vectors or {})}
        self.emotions = dict(emotions or {})
        self.owner = owner
        self.launches = launches
        self.base_changed = base_changed
        self.loss = loss
        self.base_revision = base_revision
        self.take_scores = dict(take_scores or {})
        self.take_heard = dict(take_heard or {})
        self.take_vectors = dict(take_vectors or {})
        self.reference_vector = tuple(reference_vector)
        self.made_vectors: dict[str, tuple[float, ...]] = {}  # output -> its voice print
        self.train_settings: list = []  # the TrainSettings of every training request
        self.items: list[tuple[str, object]] = []  # (op, item) of every item asked
        self.separators: list[str] = []
        self.synthesized: list = []  # the takes synthesize made (not given back already made)

    def cannot_start(self) -> bool:
        """``start_error``, or a path to mount under a folder the container cannot mount."""
        return self.start_error or any(
            Path(path).resolve().is_relative_to(folder)
            for path in self.outside
            for folder in self.unmountable
        )

    # -- what every op shares ----------------------------------------------------------------

    def _refused(self, op):
        if op in self.refuse:
            code, text = self.refuse[op]
            raise WorkerRequestError(
                f"the worker could not run {op} ({code})",
                code=code,
                details=text,
                volume=self.volume,
                project=self.project,
            )

    def _given(self):
        """Count one item given; ``StopRequested`` once the factory's budget is spent."""
        if self.owner is None or self.stop_after is None:
            return
        if self.owner.given >= self.stop_after:
            raise StopRequested("stopped as asked in {path}", path=self.project.control_path)
        self.owner.given += 1

    def _failed(self, op, item_id):
        if (op, item_id) in self.item_errors:
            code, text = self.item_errors[(op, item_id)]
            return ItemResult(item_id, None, error_code=code, error=text)
        return None

    def _write(self, value, body) -> Path:
        target = self._path(value)
        target.parent.mkdir(parents=True, exist_ok=True)
        text = body if isinstance(body, str) else json.dumps(body)
        target.write_text(text, encoding="utf-8")
        return target

    # -- the ops -----------------------------------------------------------------------------

    def media_probe(self, files):
        for value in files:
            self._given()
            self.calls.append("media_probe")
            path = self._path(value)
            if not path.exists():
                yield ItemResult(str(value), value, error_code="missing_file",
                                 error=f"{path} does not exist")  # fmt: skip
                continue
            try:
                if path.name in self.failing:
                    raise ValueError("Invalid data found when processing input")
                data = self._read(path)
                tracks = tuple(
                    MediaTrack(
                        index=t["index"],
                        kind=t["kind"],
                        codec=t["codec"],
                        language=t.get("language") or "",
                        title=t.get("title") or "",
                        channels=t.get("channels") or 0,
                        seconds=float(t.get("seconds") or 0.0),
                    )
                    for t in data["tracks"]
                )
                chapters = tuple((float(a), float(b)) for a, b in data.get("chapters", []))
                probe = MediaProbe(float(data["seconds"]), tracks, chapters)
            except (ValueError, KeyError, TypeError) as exc:
                yield ItemResult(str(value), value, error_code="failed",
                                 error=f"ffprobe {path}: {exc}")  # fmt: skip
                continue
            yield ItemResult(str(value), value, data=probe)

    def media_extract(self, items):
        self._refused("media_extract")
        for item in items:
            self._given()
            self.calls.append("media_extract")
            self.items.append(("media_extract", item))
            if failed := self._failed("media_extract", item.id):
                yield failed
                continue
            path = self._path(item.source)
            if not path.exists():
                yield ItemResult(item.id, item, error_code="missing_file",
                                 error=f"{path} does not exist")  # fmt: skip
                continue
            data = self._read(path)
            if item.kind == "subtitle":
                self._write(item.output, data["subtitles"][str(item.stream)])
                yield ItemResult(item.id, item, data=Extracted(item.output, 0.0, 0, 0))
                continue
            sound = data["audio"][str(item.stream)]
            if item.start is not None:
                sound = _window(sound, item.start, item.end)
            self._write(item.output, sound)
            found = Extracted(item.output, float(sound["seconds"]), SOURCE_RATE, 2)
            yield ItemResult(item.id, item, data=found)

    def separate(self, items, *, separator):
        self.separators.append(separator)
        self._refused("separate")
        for item in items:
            self._given()
            self.calls.append("separate")
            self.items.append(("separate", item))
            if failed := self._failed("separate", item.id):
                yield failed
                continue
            sound = self._read(item.source)
            half = (item.start + item.end) / 2
            end = half if item.id in self.short_slices else item.end
            voice = _window(sound, item.start, end)
            self._write(item.voice, voice)
            self._write(item.rest, {**voice, "words": []})
            rest_db = REST_DB if self.rest_db is None else self.rest_db
            limited = ("voice",) if item.id in self.limited else ()
            data = Separated(item.voice, item.rest, voice["seconds"], SEPARATOR_RATE,
                             MIX_DB, VOICE_DB, rest_db, limited)  # fmt: skip
            yield ItemResult(item.id, item, data=data)

    def media_assemble(self, items):
        self._refused("media_assemble")
        for item in items:
            self._given()
            self.calls.append("media_assemble")
            self.items.append(("media_assemble", item))
            if failed := self._failed("media_assemble", item.id):
                yield failed
                continue
            sounds = [self._read(path) for path in item.slices]
            lengths = [round(sound["seconds"] * 100) for sound in sounds]
            faults = join_faults(lengths, list(item.starts), 100)
            if faults:
                yield ItemResult(item.id, item, error_code="failed", error=unjoinable(faults))
                continue
            first = item.starts[0]
            joined = {"seconds": 0.0, "words": [], "loud": [], "voices": []}
            for rank, (sound, start) in enumerate(zip(sounds, item.starts, strict=True)):
                shift = start - first
                after = item.starts[rank + 1] - first if rank + 1 < len(sounds) else None
                for text, a, b in sound["words"]:
                    if after is None or a + shift < after:
                        joined["words"].append([text, round(a + shift, 3), round(b + shift, 3)])
                for key in ("loud", "voices"):
                    for a, b, *rest in sound.get(key, []):
                        joined[key].append([round(a + shift, 3), round(b + shift, 3), *rest])
                joined["seconds"] = round(shift + sound["seconds"], 3)
            self._write(item.output, joined)
            channels = 1 if item.mono or Path(item.output).name.startswith("voice") else 2
            data = Assembled(item.output, joined["seconds"], SEPARATOR_RATE, channels,
                             SLICE_LEVEL_FRAME, _levels(joined))  # fmt: skip
            yield ItemResult(item.id, item, data=data)

    def media_recordings(self, items, *, parts, min_part_seconds, link_db, floor_weight,
                         join_db, join_floor_db):  # fmt: skip
        self._refused("media_recordings")
        for item in items:
            self._given()
            self.calls.append("media_recordings")
            self.items.append(("media_recordings", item))
            if failed := self._failed("media_recordings", item.id):
                yield failed
                continue
            if item.mode == "measure":
                sound = self._read(item.audio)
                seconds = float(sound["seconds"])
                count = part_count(seconds, parts, min_part_seconds)
                found = []
                for n in range(count):
                    a, b = n * seconds / count, (n + 1) * seconds / count
                    name = _recording_at(sound, (a + b) / 2)
                    bands = [float(band % 2) * 8 * "ABC".index(name) for band in range(8)]
                    part = {"start": round(a, 3), "end": round(b, 3), "bands": bands}
                    found.append({**part, "floor": -60.0})
                record = {"format": 1, "track": item.digest, "cut": [parts, min_part_seconds]}
                self._write(item.output, {**record, "parts": found})
                yield ItemResult(item.id, item, data=RecordingsDone(item.output, count))
                continue
            found, tracks = [], {}
            for media_item in item.media_items:
                record = json.loads(self._path(media_item.spectrum).read_text(encoding="utf-8"))
                tracks[media_item.media_item] = record["track"]
                found += [{"media_item": media_item.media_item, **p} for p in record["parts"]]
            recordings = group_parts(found, link_db=link_db, floor_weight=floor_weight,
                                     join_db=join_db, join_floor_db=join_floor_db)  # fmt: skip
            for part in found:
                del part["bands"]
            self._write(item.output, {"format": 1, "inputs": item.digest, "media_items": tracks,
                                      "recordings": recordings, "parts": found})  # fmt: skip
            done = RecordingsDone(item.output, len(found), len(recordings))
            yield ItemResult(item.id, item, data=done)

    def media_join(self, items):
        """The parts' descriptions end to end, each followed by its gap; levels from ``loud``,
        as the fake ``cut_audio`` gives them."""
        self._refused("media_join")
        for item in items:
            self._given()
            self.calls.append("media_join")
            self.items.append(("media_join", item))
            if failed := self._failed("media_join", item.id):
                yield failed
                continue
            joined = {"seconds": 0.0, "words": [], "loud": [], "voices": []}
            for rank, part in enumerate(item.parts):
                sound = self._read(part.source)
                shift = joined["seconds"]
                for text, a, b in sound["words"]:
                    joined["words"].append([text, round(a + shift, 3), round(b + shift, 3)])
                for key in ("loud", "voices"):
                    for a, b, *rest in sound.get(key, []):
                        joined[key].append([round(a + shift, 3), round(b + shift, 3), *rest])
                gap = part.gap if rank + 1 < len(item.parts) else 0.0
                joined["seconds"] = round(shift + sound["seconds"] + gap, 3)
            self._write(item.output, joined)
            count = max(1, round(joined["seconds"] / LEVEL_FRAME))
            levels = tuple(
                LOUD if any(a <= (n + 0.5) * LEVEL_FRAME < b for a, b in joined["loud"]) else QUIET
                for n in range(count)
            )
            data = CutAudio(item.output, joined["seconds"], 16000, 1, LEVEL_FRAME, levels)
            yield ItemResult(item.id, item, data=data)

    def media_transcribe(self, items, language, *, detect_language=False):
        self._refused("media_transcribe")
        for item in items:
            self._given()
            self.calls.append("media_transcribe")
            self.items.append(("media_transcribe", item))
            if failed := self._failed("media_transcribe", item.id):
                yield failed
                continue
            sound = self._read(item.audio)
            words = [
                {"text": text.strip(), "start": a, "end": b, "probability": 0.9}
                for text, a, b in sound["words"]
                if a >= item.start and b <= item.end
            ]
            body = {"format": 1, "start": item.start, "end": item.end, "words": words}
            self._write(item.output, body)
            probability = self.language_probability if detect_language else None
            yield ItemResult(item.id, item, data=TranscribedSlice(item.output, len(words),
                                                                  probability))  # fmt: skip

    def media_clips(self, items, language, *, lead, tail, window_seconds, window_hop,
                    edge_word, edge_prob):  # fmt: skip
        self._refused("media_clips")
        for item in items:
            self._given()
            self.calls.append("media_clips")
            self.items.append(("media_clips", item))
            if failed := self._failed("media_clips", item.id):
                yield failed
                continue
            sound = self._read(item.audio)
            made, empty = [], []
            for window in item.windows:
                words = [w for w in sound["words"] if w[1] >= window.start and w[2] <= window.end]
                if not words:
                    empty.append(window.id)
                    continue
                start = max(window.start, words[0][1] - lead)
                end = min(window.end, words[-1][2] + tail)
                hundredths = round(start * 100)
                path = self._write(f"{item.clips_dir}/{hundredths:07d}.wav",
                                   _window(sound, start, end))  # fmt: skip
                data = path.read_bytes()
                heard = "".join(w[0] for w in words).strip()
                values = {
                    "id": f"{item.prefix}_{hundredths:07d}", "unit": window.id,
                    "file": str(path), "bytes": len(data),
                    "sha256": hashlib.sha256(data).hexdigest(), "start": round(start, 3),
                    "seconds": round(end - start, 3), "lead": round(words[0][1] - start, 3),
                    "tail": round(end - words[-1][2], 3), "edge_db": -50.0, "db": -20.0,
                    "f0": 150.0, "f0_high": 200.0, "voiced": 0.6, "centroid": 1500.0,
                    "flatness": 0.1, "clipping": 0.0, "floor_db": -60.0, "word_prob_min": 0.9,
                    "agreement": 1.0, "lang_prob": self.language_probability,
                    "text_source": "dub_text" if window.text else "heard",
                    "text": window.text or heard, "heard": heard,
                }  # fmt: skip
                values.update(self.measures.get(values["id"], {}))
                made.append(ClipMade(**values))
            self._write(item.embeddings, {"clips": [m.id for m in made]})
            yield ItemResult(item.id, item, data=ClipsMade(tuple(made), tuple(empty)))

    def _vector(self, clip) -> tuple[float, ...]:
        if clip.id in self.vectors:
            return tuple(self.vectors[clip.id])
        hundredths = clip.id.rsplit("_", 1)[1]
        sound = self._read(Path(clip.embeddings).parent / "clips" / f"{hundredths}.wav")
        longest = max(sound["voices"], key=lambda v: v[1] - v[0])
        return self.voice_vectors[longest[2]]

    def _groups(self, item) -> VoicesDone:
        """Mode ``groups``: first-fit groups under ``link``, those under ``min_group_units``
        dissolved, loose clips under ``loose_link``, in the worker's file format."""
        members: list[list] = []  # [first print, [(clip, print)...]]
        for clip in item.clips:
            vector = self._vector(clip)
            for group in members:
                if _cosine_distance(group[0], vector) < item.link:
                    group[1].append((clip, vector))
                    break
            else:
                members.append([vector, [(clip, vector)]])
        members.sort(key=lambda g: -len(g[1]))
        dissolved = [c for _, found in members if len(found) < item.min_group_units
                     for c, _ in found]  # fmt: skip
        members = [g for g in members if len(g[1]) >= item.min_group_units]
        known = json.loads(self._path(item.known).read_text(encoding="utf-8")) if item.known else {}
        clusters = []
        for first, found in members:
            vectors = [v for _, v in found]
            centre = [sum(v[i] for v in vectors) / len(vectors) for i in range(len(first))]
            media_items: dict[str, int] = {}
            for clip, _ in found:
                media_items[clip.media_item] = media_items.get(clip.media_item, 0) + 1
            near = sorted((_cosine_distance(centre, c), k) for k, c in known.items())[:2]
            clusters.append({
                "centre": centre, "clips": [c.id for c, _ in found],
                "distances": [_cosine_distance(v, centre) for v in vectors], "loose": [],
                "media_items": media_items, "nearest": [[k, d] for d, k in near],
            })  # fmt: skip
        for clip in (*item.loose, *dissolved):
            vector = self._vector(clip)
            for (first, _), cluster in zip(members, clusters, strict=True):
                if _cosine_distance(first, vector) < item.loose_link:
                    cluster["loose"].append(clip.id)
                    break
        self._write(item.output, {"format": 1, "clusters": clusters})
        return VoicesDone(item.output, len(item.clips), len(clusters))

    def media_voices(self, items, *, other_voice, far_from_centre, centre_drop):
        self._refused("media_voices")
        for item in items:
            self.calls.append("media_voices")
            self.items.append(("media_voices", item))
            if failed := self._failed("media_voices", item.id):
                yield failed
                continue
            if item.mode == "groups":
                yield ItemResult(item.id, item, data=self._groups(item))
                continue
            vectors = [self._vector(clip) for clip in item.clips]
            centre = [sum(v[i] for v in vectors) / len(vectors) for i in range(len(vectors[0]))]
            lines = ["clip\tdistance\tworst_window\tintensity\tlevel\tflags"]
            for clip, vector in zip(item.clips, vectors, strict=True):
                distance = _cosine_distance(vector, centre)
                flags = [name for name, limit in (("other_voice", other_voice),
                                                  ("far_from_centre", far_from_centre))
                         if distance > limit]  # fmt: skip
                lines.append(f"{clip.id}\t{distance:.3f}\t{distance:.3f}\t0.00\tmid\t"
                             f"{','.join(flags)}")  # fmt: skip
            media_items: dict[str, list] = {}
            for clip, vector in zip(item.clips, vectors, strict=True):
                media_items.setdefault(clip.media_item, []).append(vector)
            record = {
                "format": 1, "centre": centre,
                "media_items": {k: [sum(c) / len(v) for c in zip(*v, strict=True)]
                             for k, v in media_items.items()},
                "clips": len(vectors), "kept": len(vectors),
            }  # fmt: skip
            self._write(item.output, "\n".join(lines) + "\n")
            self._write(item.centre, record)
            yield ItemResult(item.id, item, data=VoicesDone(item.output, len(vectors)))

    def media_train_lora(self, items, settings):
        """Each mark answered at its step; a point ``step-NNNNNNN/`` at each multiple of
        ``save_every`` and at the end; ``finished`` on the last step of the run."""
        self._refused("media_train_lora")
        items = list(items)
        if not items:
            return
        if self.base_changed and self.owner is not None and not self.owner.base_refused:
            self.owner.base_refused = True
            raise WorkerRequestError("the worker could not run media_train_lora (base_changed)",
                                     code="base_changed", details="another base model",
                                     volume=self.volume, project=self.project)  # fmt: skip
        self.train_settings.append(settings)
        run = self._path(items[0].run)
        record_path = run / "launches.json"
        if self.launches is not None:
            record = {"format": 1, "base_revision": self.base_revision,
                      "launches": list(self.launches)}  # fmt: skip
        else:
            try:
                record = json.loads(record_path.read_text(encoding="utf-8"))
            except OSError:
                record = {"format": 1, "base_revision": self.base_revision, "launches": []}
            source = "latest" if record["launches"] else "start"
            record["launches"].append({"from": 0, "source": source, "stopped_at": None})
        self._write(record_path, record)
        for mark in items:
            self._given()
            self.calls.append("media_train_lora")
            self.items.append(("media_train_lora", mark))
            if failed := self._failed("media_train_lora", mark.id):
                yield failed
                continue
            end = mark.step == settings.steps
            validation = None
            for step in range(1, mark.step + 1):
                if step % settings.save_every == 0 or (end and step == mark.step):
                    folder = run / f"step-{step:07d}"
                    if not folder.exists():
                        folder.mkdir(parents=True)
                        validation = step
            saved = tuple(sorted(int(p.name[5:]) for p in run.glob("step-*")))
            yield ItemResult(mark.id, mark, data=TrainProgress(
                mark.step, self.loss, saved, validation, 1.0 if validation else None, end,
                self.base_revision,
            ))  # fmt: skip

    def synthesize(self, takes, *, language, voices, loras, references):
        """Each take written as a short silent WAV with its record (words heard, verdict);
        a take already there with its record is given back ``already_made``."""
        from fullcast.languages import get_language
        from fullcast.quality.transcript import Transcript, read_take_record, write_take_record
        from fullcast.quality.verdict import Verdict
        from fullcast.worker.protocol import TakeOutput

        self.calls.append("synthesize")
        for take in takes:
            self.items.append(("synthesize", take))
            label = "base" if take.lora is None else Path(take.lora).name
            seed = take.seeds[0]

            def given(table, default, label=label, seed=seed):
                return table.get((label, seed), table.get(label, default))

            audio = self._path(take.output)
            self.made_vectors[str(take.output)] = tuple(
                given(self.take_vectors, self.reference_vector)
            )
            failed = self._failed("synthesize", take.id) or self._failed(
                "synthesize", f"{label}/{seed}"
            )
            if failed:
                yield ItemResult(take.id, take, error_code=failed.error_code, error=failed.error)
                continue
            record = read_take_record(audio) if audio.is_file() else None
            if record is not None and record.verdict is not None:
                yield ItemResult(take.id, take, data=TakeOutput(
                    take.output, 0.1, 16000, record.verdict, already_made=True))  # fmt: skip
                continue
            self.synthesized.append(take)
            audio.parent.mkdir(parents=True, exist_ok=True)
            with wave.open(str(audio), "wb") as handle:
                handle.setnchannels(1)
                handle.setsampwidth(2)
                handle.setframerate(16000)
                handle.writeframes(b"\0\0" * 1600)
            verdict = Verdict(float(given(self.take_scores, 0.9)))
            heard = str(given(self.take_heard, take.text))
            code = get_language(language).code
            write_take_record(audio, Transcript(heard, code), verdict, 1)
            yield ItemResult(take.id, take, data=TakeOutput(take.output, 0.1, 16000, verdict))

    def embed(self, files):
        """A take of ``synthesize``: its variant's print; a recording described in JSON: the
        print of its longest voice (``VECTORS``); anything else: ``reference_vector``. As the
        real session, each item is the worker's name of the file (project-relative inside it)
        and its source the value given."""
        from fullcast.worker.protocol import Embedding

        root = self.root.resolve()
        for name in files:
            self.calls.append("embed")
            path = self._path(name).resolve()
            item = path.relative_to(root).as_posix() if path.is_relative_to(root) else str(name)
            vector = self.made_vectors.get(item)
            if vector is None:
                try:
                    data = self._read(path)
                    vector = VECTORS[max(data["voices"], key=lambda v: v[1] - v[0])[2]]
                except (OSError, ValueError, KeyError, TypeError):
                    vector = self.reference_vector
            yield ItemResult(item, name, data=Embedding(tuple(vector)))

    def media_emotion(self, items):
        self._refused("media_emotion")
        for item in items:
            self._given()
            self.calls.append("media_emotion")
            self.items.append(("media_emotion", item))
            if failed := self._failed("media_emotion", item.id):
                yield failed
                continue
            if not self._path(item.audio).exists():
                yield ItemResult(item.id, item, error_code="missing_file",
                                 error=f"{item.audio} does not exist")  # fmt: skip
                continue
            scores = tuple(self.emotions.get(item.id, EMOTION_SCORES))
            yield ItemResult(item.id, item, data=EmotionScores(EMOTION_LABELS, scores))


def _recording_at(sound: dict, t: float) -> str:
    return next((name for a, b, name in sound.get("recordings", []) if a <= t < b), "A")


def _cosine_distance(a, b) -> float:
    dot = sum(x * y for x, y in zip(a, b, strict=True))
    norm = math.sqrt(sum(x * x for x in a)) * math.sqrt(sum(y * y for y in b))
    return 1.0 - dot / norm if norm else 0.0


class MediaSessions:
    """The session factory: it keeps every session it made (``made``), each with the
    ``outside`` paths it was given and its ``calls``; ``given`` counts the items of the media
    ops given across them (``stop_after``)."""

    def __init__(self, **options):
        self.options = options
        self.made: list[FakeMediaSession] = []
        self.given = 0
        self.base_refused = False

    @property
    def calls(self) -> list[str]:
        return [call for session in self.made for call in session.calls]

    def items(self, op: str) -> list:
        return [item for session in self.made for name, item in session.items if name == op]

    @contextmanager
    def __call__(self, project, volume, *, outside=()):
        session = FakeMediaSession(project, volume, outside, owner=self, **self.options)
        self.made.append(session)
        if session.cannot_start():
            # what the worker printed cites the files it was to read: details only
            said = "; ".join(
                f"cannot open {path}"
                for folder in session.outside
                for path in (sorted(Path(folder).iterdir()) if Path(folder).is_dir() else [folder])
            )
            raise WorkerStartError("the worker exited while starting", said or None)
        yield session


def install(monkeypatch, **options) -> MediaSessions:
    """Every session of the code under test is a ``FakeMediaSession``; a real one fails."""
    sessions = MediaSessions(**options)
    monkeypatch.setattr(prepare, "default_session", lambda: sessions)

    def refuse(self):
        raise AssertionError("a real WorkerSession was opened under fake_media_session.install")

    monkeypatch.setattr(WorkerSession, "__enter__", refuse)
    return sessions
