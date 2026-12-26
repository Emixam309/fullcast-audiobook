"""A fake GPU worker for the session tests: the real message loop with fake ops, no Docker.

    python fake_worker.py --state DIR [--scenario a,b=1] [--delay S] <worker args>

Scenarios (comma-separated; counters are per process unless stated):
  slow-start=S     sleep S seconds before "ready"
  exit-on-start    exit with code 4 before "ready"
  bad-protocol     announce protocol 99
  garbage          print junk on stdout, before "ready" and between results
  crash-after=N    exit with code 5 after N results
  hang-after=N     stop answering after N results (never returns)
  once             hang only in the first launch of this state folder
  load-seconds=S   stay S seconds in the "loading" phase before working
  start-seconds=S  then S seconds in the "starting" phase (an engine start)
  item-error=ID    report item ID as failed
  large            a 4 MB result and 8 MB of stderr
  stderr-text=T    print T on stderr at start
  secret=T         use T as the text of item errors and request errors
  request-error    fail the whole request (error "failed", message from secret=)
  cuda-leak        report cuda_initialized=true on release
  bad-version      speak protocol version 2 on the wire
  wire-version-only  speak version 2 on the wire but claim protocol 1 in "ready"
Every launch and request is recorded in DIR (launches.jsonl, requests.jsonl).
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

from fullcast.worker import main as worker_main
from fullcast.worker import protocol
from fullcast.worker.protocol import (
    OPS,
    Alignment,
    CutAudio,
    Embedding,
    Encoded,
    TakeOutput,
    Transcript,
    Word,
    to_dict,
)


def parse_scenario(text: str) -> dict[str, str]:
    out = {}
    for part in filter(None, text.split(",")):
        key, _, value = part.partition("=")
        out[key] = value
    return out


def record(path: Path, data: dict) -> None:
    with open(path, "a", encoding="utf-8") as handle:
        handle.write(json.dumps(data) + "\n")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--state", required=True)
    parser.add_argument("--scenario", default="")
    parser.add_argument("--delay", type=float, default=0.0)
    args, rest = parser.parse_known_args()
    scenario = parse_scenario(args.scenario)
    state = Path(args.state)
    state.mkdir(parents=True, exist_ok=True)
    launches = state / "launches.jsonl"
    launch = (len(launches.read_text().splitlines()) if launches.exists() else 0) + 1
    record(launches, {"launch": launch, "pid": os.getpid()})

    if "stderr-text" in scenario:
        print(scenario["stderr-text"], file=sys.stderr, flush=True)
    if "slow-start" in scenario:
        time.sleep(float(scenario["slow-start"]))
    if "exit-on-start" in scenario:
        sys.exit(4)
    if "garbage" in scenario:
        sys.stdout.write('not json at all\n{"v": 1}\n[1, 2]\n{"v": 1, "type": "result"\n')
        sys.stdout.flush()
    if "bad-protocol" in scenario:
        worker_main.PROTOCOL_VERSION = 99
    if "bad-version" in scenario:
        protocol.PROTOCOL_VERSION = 2
        worker_main.PROTOCOL_VERSION = 2
    if "wire-version-only" in scenario:
        protocol.PROTOCOL_VERSION = 2
    if "cuda-leak" in scenario:
        worker_main._cuda_initialized = lambda: True
    secret = scenario.get("secret", "")
    if "large" in scenario:
        sys.stderr.write("x" * (8 * 2**20) + "\n")
        sys.stderr.flush()

    hang_enabled = "hang-after" in scenario and ("once" not in scenario or launch == 1)
    results = 0

    def fake(ctx: worker_main.RequestContext, params) -> None:
        nonlocal results
        spec = OPS[ctx_op[0]]
        items = spec.items(params)
        record(
            state / "requests.jsonl",
            {"launch": launch, "op": spec.name, "params": to_dict(params)},
        )
        if "request-error" in scenario:
            raise worker_main.OpError("failed", f"request failed: {secret}")
        if spec.name == "phonemes" and "no-phonemes" in scenario:
            from fullcast.worker.checks import PHONEMES_REBUILD

            raise worker_main.OpError("not_implemented", PHONEMES_REBUILD)
        ctx.progress(0, len(items), "loading")
        if "load-seconds" in scenario:
            time.sleep(float(scenario["load-seconds"]))
        if "start-seconds" in scenario:  # an engine that really starts
            ctx.progress(0, len(items), "starting")
            time.sleep(float(scenario["start-seconds"]))
        ctx.progress(0, len(items))
        for done, item in enumerate(items):
            if ctx.cancelled:
                break
            if hang_enabled and results >= int(scenario["hang-after"]):
                time.sleep(3600)
            if "crash-after" in scenario and results >= int(scenario["crash-after"]):
                os._exit(5)
            time.sleep(args.delay)
            key = spec.key(item)
            if scenario.get("item-error") == key:
                ctx.item_error(key, "failed", f"could not do {key} {secret}")
            elif spec.name == "transcribe" and item.endswith(".voice.flac"):
                ctx.result(key, fake_voice_words(scenario))
            elif spec.name == "voice_distances":
                from fake_distances import fake_distances

                ctx.result(key, fake_distances(ctx, params, item))
            else:
                ctx.result(key, make_result(ctx, spec.name, item, "large" in scenario))
            results += 1
            ctx.progress(done + 1, len(items))
            if "garbage" in scenario:
                ctx.worker.channel.write_raw(b"\x00\xffgarbage\n{broken json\n")

    ctx_op = [""]

    def handler_for(op: str):
        def handler(ctx, params):
            ctx_op[0] = op
            fake(ctx, params)

        return handler

    handlers = {op: handler_for(op) for op in OPS if op != "probe"}
    handlers["probe"] = worker_main.probe
    handlers.update(fake_music_handlers(scenario, state, launch))
    worker_main.main(rest, handlers)


def fake_voice_words(scenario: dict[str, str]) -> Transcript:
    """What is heard on a track's separated voice: ``music-words=N`` sure words and two
    unsure ones."""
    sure = int(scenario.get("music-words", "0"))
    words = tuple(Word("Marigold", 0.0, 1.0, p) for p in [0.9] * sure + [0.4, 0.1])
    return Transcript(" ".join(w.text for w in words), "en", words)


def make_result(ctx, op: str, item, large: bool):
    if op == "synthesize":
        path = ctx.resolve(item.output)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"RIFF")
        return TakeOutput(item.output, 1.0, 48000)
    if op == "transcribe":
        return Transcript(text="t" * (4 * 2**20) if large else f"text of {item}", language="en")
    if op == "align_text":
        return Alignment(words=())
    if op == "cut_audio":
        path = ctx.resolve(item.output)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"RIFF")
        return CutAudio(item.output, 1.0, 48000, 1, 0.02, (-20.0, -60.0))
    if op == "encode_m4b":
        return fake_encode(ctx, item)
    if op in MEDIA_FAKES:
        return MEDIA_FAKES[op](ctx, item)
    if op == "force_words":
        from fake_forced import fake_force_words

        return fake_force_words(item)
    if op == "phonemes":
        from fake_phonemes import fake_phonemes

        return fake_phonemes(item)
    if op == "embed":
        from fake_embeddings import fake_embedding

        return fake_embedding(item)
    return Embedding(vector=(0.25, 0.5))


def fake_encode(ctx, item) -> Encoded:
    """No ffmpeg here: the output holds what it was asked to encode, as JSON, so a test can
    read its chapters and tags back."""
    path = ctx.resolve(item.output)
    path.parent.mkdir(parents=True, exist_ok=True)
    body = json.dumps(to_dict(item), ensure_ascii=False).encode("utf-8")
    path.write_bytes(body)
    seconds = item.chapters[-1].end_ms / 1000 if item.chapters else 0.0
    return Encoded(item.output, seconds, len(body), -22.0, 6.0)


# -- music ops (lot M) --


def fake_music_handlers(scenario: dict[str, str], state: Path, launch: int | None = None) -> dict:
    """A fake handler for every ``music_*`` op of ``OPS``. Each records its request in
    ``requests.jsonl``, then answers item by item. Scenarios: ``music-seconds=S`` (the length
    ``music_probe`` gives, and that of what ``music_decode`` writes, 60 by default; the
    decoding's ``pcm_sha256`` is the SHA-256 of its source path); ``no-outside`` (an item
    whose ``source`` lies outside the worker's root fails as ``missing_file``, as in a
    container that cannot mount it);
    ``item-error=ID`` (item ID fails, its message holding its source path);
    ``music-same=A+B`` (``music_fingerprint``: item A matches B, share 0.9 at offset 0; it
    writes a few bytes at ``output`` and at its ``.chroma.npy``; ``music-offset=S``,
    ``music-share=F`` change the match; ``music-chroma=A+B``: item A's chroma is close to B's,
    by ``music-correlation=F``, 0.95 by default).
    ``music_recognize`` writes a cues file of one fixed passage (track ``t0001``) at each
    item's ``output``. ``music_render``
    places the job's chains with the real placing, writes a few bytes at ``output`` and gives
    one cue per leg (an opening's or an ending's job: as long as its track, one cue).
    ``music_beats`` writes a grid at 120 per minute over ``music-seconds``;
    ``no-beats``: the whole request fails as ``not_implemented`` (the image has no beats
    model); ``beats-error=TEXT``: it fails as ``failed`` with TEXT. ``music_analyze`` writes a
    minimal valid analysis whose mode follows the item (``manual`` with a grid, ``full`` with
    a beats file holding beats, else ``degraded``); ``music_structure`` fails as
    ``not_implemented`` (an image without the structure layer) unless the scenario has
    ``structure``: then it writes a structure file at 100 per minute, a downbeat every 4 beats,
    two segments (``intro`` to 9.5 s, then ``verse``); ``no-pulse``: the beats model finds no
    beat; ``analysis-bad=ID``: item ID's analysis
    is not well formed. ``music_candidates`` gives a fixed loop (from 20 s back to 10 s,
    origin ``sections``; its fade ``candidates-fade=N``, 240 by default); ``candidates-mixed``:
    also a stop at 30 s, origin ``silence``. With ``tolerant``, ``music_recognize``'s passage
    is marked ``tolerant``, lies at 60 s (away from the strict one) and ``music-weak=N`` says N
    hints were left out for their votes. ``music_vocals`` gives the share
    ``music-voice-share=F`` (0 by default), and the track's first 8 s as vocal free when it is
    sung; ``music_excerpt`` writes a few bytes at ``output``. ``music_instruments`` writes the
    prints file of a track heard as a piano and a violin (``no-instruments``: an image without
    the model). ``music_hints`` gives -18 LUFS and 2 attacks per second, and for an item with a
    chroma the other track of ``music-twins=A+B`` when its chroma is given. ``music_variants``
    keeps each melody and, for ``music-variants=A+B``, finds the pair on the second of the two
    it compares: 0.46, B 3 semitones above A, the passage at 12 s in A and 40 s in B.
    ``music_moods`` is the real op."""
    current: dict = {}  # the params of the request being answered
    import hashlib

    from fullcast.worker.protocol import (
        MusicChromaMatch,
        MusicDecoded,
        MusicFingerprinted,
        MusicMatch,
        MusicProbed,
        MusicRecognized,
    )

    def answer(ctx, op: str, item):
        seconds = float(scenario.get("music-seconds", "60"))
        if op == "music_probe":
            return MusicProbed(seconds, "flac", 48000, 2)
        if op == "music_decode":
            path = ctx.resolve(item.output)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"fLaC")
            digest = hashlib.sha256(item.source.encode("utf-8")).hexdigest()
            return MusicDecoded(item.output, 48000, 2, 16, int(seconds * 48000), digest)
        if op == "music_render" and "music-refuse" in scenario:
            # ``music-refuse=ID``: transition ID differs from its sound; written all the same
            import dataclasses

            return dataclasses.replace(fake_render(ctx, item),
                                       refused=(scenario["music-refuse"],))  # fmt: skip
        if op == "music_render":
            return fake_render(ctx, item)
        if op in ("music_beats", "music_analyze", "music_structure"):
            return fake_beats_or_analysis(ctx, op, item, seconds, scenario)
        if op == "music_fingerprint":
            path = ctx.resolve(item.output)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"\x93NUMPY")
            same = scenario.get("music-same", "").split("+")
            offset = float(scenario.get("music-offset", "0"))
            share = float(scenario.get("music-share", "0.9"))
            matches = (MusicMatch(same[1], share, offset),) if same[0] == item.id else ()
            path.with_suffix(".chroma.npy").write_bytes(b"\x93NUMPY")
            tones = scenario.get("music-chroma", "").split("+")
            correlation = float(scenario.get("music-correlation", "0.95"))
            close = (MusicChromaMatch(tones[1], correlation),) if tones[0] == item.id else ()
            return MusicFingerprinted(item.output, 100, matches, close)
        if op == "music_recognize":
            path = ctx.resolve(item.output)
            path.parent.mkdir(parents=True, exist_ok=True)
            cue = {"start": 12.0, "end": 40.0, "track": "t0001", "track_offset": 5.0, "votes": 30,
                   "pass": "strict", "confirmed": None}  # fmt: skip
            if getattr(current.get("params"), "tolerant", False):
                cue |= {"start": 60.0, "end": 88.0, "pass": "tolerant"}
            document = {"format": 1, "source": Path(item.output).parent.name,
                        "media_item": item.id, "cues": [cue]}  # fmt: skip
            if cue["pass"] == "tolerant":
                document["left_out_votes"] = int(scenario.get("music-weak", "0"))
            path.write_text(json.dumps(document), encoding="utf-8")
            return MusicRecognized(item.output, 1)
        if op == "music_candidates":
            from fullcast.worker.protocol import MusicCandidate, MusicCandidates

            fade = int(scenario.get("candidates-fade", "240"))
            found = [MusicCandidate("loop", 20 * 48000, 10 * 48000, fade, "sqrt", "sections",
                                    bars=5, on_articulation=True, grid="full")]  # fmt: skip
            if "candidates-mixed" in scenario:
                found.append(MusicCandidate("stop", 30 * 48000, None, 0, "linear", "silence",
                                            silence_after_s=1.5))  # fmt: skip
            return MusicCandidates(tuple(found))
        if op == "music_align":
            return fake_align(item, scenario)
        if op == "music_splice":
            return fake_splice(ctx, item, scenario)
        if op == "music_vocals":
            from fullcast.worker.protocol import MusicSpan, MusicVocals

            share = float(scenario.get("music-voice-share", "0"))
            free = (MusicSpan(0.0, 8.0),) if share else (MusicSpan(0.0, seconds),)
            return MusicVocals(seconds, share, free)
        if op == "music_hints":
            from fullcast.worker.protocol import MusicHinted

            params = current["params"]
            given = {k.id for k in params.known} | {i.id for i in params.items if i.chroma}
            pair = scenario.get("music-twins", "").split("+")
            found = [o for o in pair if item.id in pair and o != item.id and o in given]
            close = tuple(MusicChromaMatch(o, 0.95) for o in found) if item.chroma else None
            return MusicHinted(2.0, -18.0, close)
        if op == "music_variants":
            return fake_variants(ctx, current["params"], scenario, item)
        if op == "music_instruments":
            from fullcast.music.instruments import MODEL, REVISION
            from fullcast.worker.protocol import MusicInstrumented

            path = ctx.resolve(item.output)
            path.parent.mkdir(parents=True, exist_ok=True)
            ctx.resolve(item.prints).write_bytes(b"\x93NUMPY")
            document = {
                "format": 1, "track": item.id, "pcm_sha256": item.pcm_sha256,
                "model": {"name": MODEL, "revision": REVISION},
                "instruments": [["Piano", 0.41], ["Violin, fiddle", 0.22]],
                "print": [1.0, 0.0], "starts": [0.0],
            }  # fmt: skip
            path.write_text(json.dumps(document), encoding="utf-8")
            return MusicInstrumented(1)
        if op == "music_excerpt":
            from fullcast.worker.protocol import MusicExcerpt

            path = ctx.resolve(item.output)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"fLaC")
            return MusicExcerpt(item.output, round(item.end - item.start, 3))
        raise worker_main.OpError("not_implemented", f"no fake for {op}")

    def handler_for(op: str):
        def handler(ctx, params) -> None:
            spec = OPS[op]
            items = spec.items(params)
            record(
                state / "requests.jsonl", {"launch": launch, "op": op, "params": to_dict(params)}
            )
            current["params"] = params
            if op == "music_beats" and "no-beats" in scenario:
                from fullcast.worker.music_beats import REBUILD

                raise worker_main.OpError("not_implemented", REBUILD)
            if op == "music_beats" and "beats-error" in scenario:
                raise worker_main.OpError("failed", scenario["beats-error"])
            if op == "music_instruments" and "no-instruments" in scenario:
                from fullcast.worker.music_instruments import REBUILD as NO_INSTRUMENTS

                raise worker_main.OpError("not_implemented", NO_INSTRUMENTS)
            if op == "music_structure" and "structure" not in scenario:
                raise worker_main.OpError("not_implemented", STRUCTURE_LAYER_LINE)
            root = Path(ctx.worker.root).resolve()
            ctx.progress(0, len(items))
            for done, item in enumerate(items):
                if ctx.cancelled:
                    break
                key = spec.key(item)
                source = getattr(item, "source", None)
                path = None if source is None else ctx.resolve(source).resolve()
                if path is not None and (
                    not path.is_file()
                    or ("no-outside" in scenario and not path.is_relative_to(root))
                ):
                    ctx.item_error(key, "missing_file", f"{source} does not exist")
                elif str(scenario.get("item-error")) == key:
                    ctx.item_error(key, "failed", f"cannot read {source}")
                else:
                    ctx.result(key, answer(ctx, op, item))
                ctx.progress(done + 1, len(items))

        return handler

    def moods(ctx, params) -> None:  # the real op: numpy only, on the prints a test plants
        from fullcast.worker import music_moods

        record(state / "requests.jsonl", {"launch": launch, "op": "music_moods",
                                          "params": to_dict(params)})  # fmt: skip
        music_moods.music_moods(ctx, params)

    handlers = {op: handler_for(op) for op in OPS if op.startswith("music_")}
    return handlers | {"music_moods": moods}


def fake_variants(ctx, params, scenario: dict, item):
    """As the real op, ``item`` is compared with the known tracks that are not asked and with
    the items before it."""
    from fullcast.worker.protocol import MusicVariant, MusicVaried

    path = ctx.resolve(item.melody)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"\x93NUMPY")
    path.with_suffix(".json").write_text(json.dumps({"pcm_sha256": item.pcm_sha256}), "utf-8")
    asked = [i.id for i in params.items]
    given = {k.id for k in params.known if k.id not in asked} | set(asked[: asked.index(item.id)])
    pair = str(scenario.get("music-variants", "")).split("+")
    if item.id not in pair:
        return MusicVaried(())
    a, b = pair
    seen = {a: (b, 3, 12.0, 40.0), b: (a, -3, 40.0, 12.0)}
    other, semitones, at_s, other_at_s = seen[item.id]
    found = (MusicVariant(other, 0.46, semitones, at_s, other_at_s),)
    return MusicVaried(found if other in given else ())


def fake_align(item, scenario: dict):
    """``music_align`` follows ``music-align=yes|no|ambiguous|left-out`` (``yes`` by default);
    with ``yes`` it gives one candidate, origin ``source``, at the points it received;
    ``left-out`` is confirmed with no candidate (a rule left it out)."""
    from fullcast.worker.protocol import MusicAligned, MusicCandidate

    spec = json.loads(item.spec)
    how = scenario.get("music-align", "yes")
    from_ = None if spec.get("from") is None else round(float(spec["from"]) * 48000)
    to = round(float(spec["to"]) * 48000)
    if how == "left-out":
        return MusicAligned(True, 0.2, 0.2, from_, to, quality=0.8)
    if how != "yes":
        return MusicAligned(False, 0.0, 0.0, from_, to, ambiguous=how == "ambiguous",
                            quality=0.7 if how == "ambiguous" else 0.1)  # fmt: skip
    if spec["kind"] == "entry":
        found = MusicCandidate("entry", None, to, 1440, "ramp", "source", grid="full",
                               on_articulation=True)  # fmt: skip
    else:
        found = MusicCandidate(spec["kind"], from_, to, 240, "sqrt", "source", grid="full",
                               on_articulation=True)  # fmt: skip
    return MusicAligned(True, 0.2, 0.2, from_, to, candidates=(found,), quality=0.8,
                        at_s=float(spec["at_s"]))  # fmt: skip


# what the worker says for an image built without the structure layer (the registry's line)
STRUCTURE_LAYER_LINE = (
    "the structure model needs an optional part of the engine image that this image was built "
    "without: rebuild the image with --build-arg STRUCTURE_MODEL=1 (docs/developing/engine.md, "
    "section 4)"
)


def fake_beats_or_analysis(ctx, op, item, seconds, scenario):
    """What the fake worker answers for ``music_beats`` and ``music_analyze``."""
    from fullcast.music.analysis import (
        ANALYZER,
        grid_beats,
        read_beats_file,
        read_structure_file,
        snap_segments,
        to_samples,
    )
    from fullcast.worker.protocol import MusicAnalyzed, MusicBeats, MusicStructured

    path = ctx.resolve(item.output)
    path.parent.mkdir(parents=True, exist_ok=True)
    if op == "music_beats":
        pulse = "no-pulse" not in scenario
        beats = [round(k * 0.5, 3) for k in range(int(seconds * 2))] if pulse else []
        bpm = 120.0 if pulse else 0.0
        document = {"format": 1, "pcm_sha256": item.pcm_sha256, "beats": beats,
                    "downbeats": beats[::4], "bpm": bpm}  # fmt: skip
        path.write_text(json.dumps(document), encoding="utf-8")
        return MusicBeats(item.output, len(beats), len(beats[::4]), bpm)
    if op == "music_structure":
        end = int(seconds * 48000)
        beats = list(range(0, end, 28800))  # 0.6 s
        document = {"format": 1, "track": item.id, "pcm_sha256": item.pcm_sha256,
                    "model": {"name": "harmonix-all", "revision": "0" * 40}, "bpm": 100.0,
                    "beats": beats, "downbeats": beats[::4],
                    "segments": [{"start": 0, "end": 456000, "label": "intro"},
                                 {"start": 456000, "end": end, "label": "verse"}]}  # fmt: skip
        path.write_text(json.dumps(document), encoding="utf-8")
        return MusicStructured(item.output, 100.0, len(beats), len(beats[::4]), 2)
    measured = (read_beats_file(ctx.resolve(item.beats), item.pcm_sha256)
                if item.beats else None)  # fmt: skip
    structure = (read_structure_file(ctx.resolve(item.structure), item.pcm_sha256)
                 if item.structure else None)  # fmt: skip
    if item.grid:
        mode, (beats, downbeats, bpm) = "manual", grid_beats(item.grid)
    elif structure is not None and structure.usable:
        mode, beats, downbeats, bpm = ("full", list(structure.beats), list(structure.downbeats),
                                       structure.bpm)  # fmt: skip
    elif measured is not None and measured.usable:
        mode, beats, downbeats, bpm = ("full", to_samples(measured.beats),
                                       to_samples(measured.downbeats), measured.bpm)  # fmt: skip
    else:
        mode, beats, downbeats, bpm = "degraded", [0, 24000], [], 120.0
    section = {"start": 0, "end": int(seconds * 48000), "kind": "loud", "level_db": 0.0,
               "slope_db_10s": 0.0, "brightness": 0.0}  # fmt: skip
    document = {
        "format": 1, "track": item.id, "pcm_sha256": item.pcm_sha256,
        "analyzer": {"name": ANALYZER[0], "version": ANALYZER[1], "mode": mode},
        "bpm": bpm, "beats": beats, "downbeats": downbeats, "sections": [section],
        "silences": [], "articulations": [
            {"at": 0, "kind": "section", "confirmed": False, "novelty": 0.0},
            {"at": 96000, "kind": "phrase", "confirmed": True, "novelty": 0.412}],
        "repeats": [{"a": 0, "b": 384000, "bars": 8, "score": 0.91, "gap_db": 1.2}],
        "key_moment": {"at": 96000, "reason": "end of the last rise"}, "uniform": False,
    }  # fmt: skip
    if mode == "degraded":
        document["degraded"] = "no_beats" if measured is not None else "no_model"
    if structure is not None:
        document["segments"] = snap_segments(structure.segments, downbeats)
    if scenario.get("analysis-bad") == item.id:
        document["sections"] = [{"start": "soon"}]
    path.write_text(json.dumps(document), encoding="utf-8")
    return MusicAnalyzed(item.output, mode, bpm, 1, 0, 1, False)


def fake_render(ctx, item):
    """A ``MusicRendered`` true to the job's placing (``fullcast.music.placing``), without a
    sound: the file at ``output`` holds a few bytes."""
    from fullcast.music import placing
    from fullcast.worker.protocol import MusicRendered, RenderedCue

    job = json.loads(item.job)
    if job["kind"] in placing.BOOKEND_KINDS:
        return fake_bookend(ctx, item, job)
    voice = placing.voice_from_job(job["voice"])
    chains = placing.chains(job, voice)
    placement = placing.place(voice, chains, placing.limits(job["placing"]))
    path = ctx.resolve(item.output)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"fLaC")
    cues = []
    for index, (chain, placed) in enumerate(zip(chains, placement.chains, strict=True)):
        at = placed.start
        for leg in chain.legs:
            entry = job["tracks"][leg.track]
            spans = placing._leg_route(leg)  # the route the leg plays, loops included
            played = sum(span.stop - span.start for span in spans)
            cues.append(RenderedCue(leg.cue, "cue", index, leg.track, entry["pcm_sha256"] or "",
                                    at, at + played, spans[-1].stop, placed.shift / 48000,
                                    tuple(s.id for s in leg.path), 0.0))  # fmt: skip
            at += played
    warnings: tuple[str, ...] = ()
    early = job.get("ending_start")  # the ending's track to the end of the voice, at -20 dB
    if early is not None:
        limits = placing.limits(job["placing"])
        before = round(early["before_end_s"] * 48000)
        start = placing.early_start(voice, placement, before, limits)
        if start is None:
            warnings = ("early_start_impossible",)
        else:
            entry = job["tracks"][early["track"]]
            cues.append(RenderedCue("ending_start", "ending_start", len(placement.chains),
                                    early["track"], entry["pcm_sha256"] or "", start,
                                    placement.length, placement.length - start, 0.0, (), -20.0,
                                    -20.0))  # fmt: skip
    return MusicRendered(item.output, placement.length, placement.voice_offset, placement.tail,
                         tuple(cues), placing.coverage(voice, placement), warnings,
                         ())  # fmt: skip


def fake_bookend(ctx, item, job):
    """An opening's or an ending's ``MusicRendered``: as long as its track, one cue; a few
    bytes at ``output``."""
    from fullcast.worker.protocol import MusicRendered, RenderedCue

    track = job["part"]["track"]
    length = job["tracks"][track]["samples"]
    path = ctx.resolve(item.output)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"fLaC")
    begin = job.get("continue_from") or 0  # an ending that goes on from the last chapter
    cue = RenderedCue(job["kind"], job["kind"], 0, track, job["tracks"][track]["pcm_sha256"] or "",
                      0, length - begin, length, 0.0, (), 0.0)  # fmt: skip
    return MusicRendered(item.output, length - begin, 0, 0, (cue,), 1.0, (), ())


def fake_splice(ctx, item, scenario):
    """``music_splice``: in mode ``listen`` or ``extract``, a few bytes at ``output``, the
    SHA-256 of the spec as the sound's digest and a splice at 10 s (``listen``); in mode
    ``verify``, nothing written and ``how`` = the scenario ``music-verify=HOW`` (``same`` by
    default; ``tolerance`` gives a residual, ``failed`` a difference)."""
    import hashlib

    from fullcast.worker.protocol import MusicSpliced

    spec = json.loads(item.spec)
    digest = hashlib.sha256(item.spec.encode("utf-8")).hexdigest()
    if spec["mode"] == "verify":
        how = scenario.get("music-verify", "same")
        gaps = {"same": 0, "rounding": 1, "tolerance": 3, "failed": 900}
        residual = -72.5 if how == "tolerance" else None
        return MusicSpliced("", 960000, digest, (480000,), how, gaps[how], residual)
    if spec["mode"] == "heard":  # a sound heard elsewhere: nothing written, a splice at 10 s
        return MusicSpliced("", 960000, digest, (480000,))
    path = ctx.resolve(item.output)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"fLaC")
    if spec["mode"] == "extract":
        return MusicSpliced(item.output, spec["to"] - spec["from"], digest)
    return MusicSpliced(item.output, 960000, digest, (480000,))


# -- media ops (lot V) --


def _fake_output(ctx, output: str) -> None:
    path = ctx.resolve(output)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"fLaC")


def fake_media_probe(ctx, item) -> protocol.MediaProbe:
    tracks = (
        protocol.MediaTrack(0, "video", "h264", "", "", 0, 60.0),
        protocol.MediaTrack(1, "audio", "aac", "eng", "", 2, 60.0),
        protocol.MediaTrack(2, "subtitle", "ass", "eng", "", 0, 60.0),
    )
    return protocol.MediaProbe(60.0, tracks)


def fake_media_extract(ctx, item) -> protocol.Extracted:
    _fake_output(ctx, item.output)
    if item.kind == "subtitle":
        return protocol.Extracted(item.output, 0.0, 0, 0)
    return protocol.Extracted(item.output, 60.0, 48000, 2)


def fake_media_assemble(ctx, item) -> protocol.Assembled:
    _fake_output(ctx, item.output)
    channels = 1 if item.mono else 2
    return protocol.Assembled(item.output, 1.0, 48000, channels, 0.1, (-20.0,) * 10)


def fake_separate(ctx, item) -> protocol.Separated:
    _fake_output(ctx, item.voice)
    _fake_output(ctx, item.rest)
    seconds = round(item.end - item.start, 3)
    return protocol.Separated(item.voice, item.rest, seconds, protocol.SEPARATOR_RATE,
                              -20.0, -23.0, -26.0)  # fmt: skip


def fake_media_transcribe(ctx, item) -> protocol.TranscribedSlice:
    path = ctx.resolve(item.output)
    path.parent.mkdir(parents=True, exist_ok=True)
    record = {"format": 1, "start": item.start, "end": item.end, "words": []}
    path.write_text(json.dumps(record), encoding="utf-8")
    return protocol.TranscribedSlice(item.output, 0)


def fake_media_clips(ctx, item) -> protocol.ClipsMade:
    clips = []
    for w in item.windows:
        centi = f"{int(round(w.start * 100)):07d}"
        measures = (0.15, 0.35, -60.0, -20.0, 200.0, 260.0, 0.6, 1500.0, 0.05, 0.0, -60.0)
        clips.append(protocol.ClipMade(f"{item.prefix}_{centi}", w.id,
                                       f"{item.clips_dir}/{centi}.wav", 0, "", w.start,
                                       round(w.end - w.start, 3), *measures, 0.9, 1.0, 0.95,
                                       "heard", "", ""))  # fmt: skip
    return protocol.ClipsMade(tuple(clips), ())


def fake_media_voices(ctx, item) -> protocol.VoicesDone:
    _fake_output(ctx, item.output)
    if item.centre:
        _fake_output(ctx, item.centre)
    return protocol.VoicesDone(item.output, len(item.clips))


def fake_media_recordings(ctx, item) -> protocol.RecordingsDone:
    _fake_output(ctx, item.output)
    return protocol.RecordingsDone(item.output, 1)


def fake_media_join(ctx, item) -> protocol.CutAudio:
    _fake_output(ctx, item.output)
    seconds = round(len(item.parts) + sum(part.gap for part in item.parts), 3)
    return protocol.CutAudio(item.output, seconds, 24000, 1, protocol.LEVEL_FRAME, (-20.0,) * 10)


def fake_media_emotion(ctx, item) -> protocol.EmotionScores:
    return protocol.EmotionScores(("neu", "ang", "hap", "sad"), (0.4, 0.3, 0.2, 0.1))


MEDIA_FAKES = {
    "media_probe": fake_media_probe,
    "media_extract": fake_media_extract,
    "media_assemble": fake_media_assemble,
    "separate": fake_separate,
    "media_transcribe": fake_media_transcribe,
    "media_clips": fake_media_clips,
    "media_voices": fake_media_voices,
    "media_recordings": fake_media_recordings,
    "media_join": fake_media_join,
    "media_emotion": fake_media_emotion,
}


def fake_media_train_lora(ctx, item) -> protocol.TrainProgress:
    """No trainer here: each mark is reached at once, with a loss that falls with the step."""
    return protocol.TrainProgress(item.step, round(1.0 / (1 + item.step), 6), (item.step,),
                                  base_revision="fake")  # fmt: skip


MEDIA_FAKES["media_train_lora"] = fake_media_train_lora


if __name__ == "__main__":
    main()
