"""The real worker loop and synthesis op on a fake engine image (no GPU), for generate tests.

    python fake_engine_worker.py --state DIR <worker args>

``DIR/backend.json`` sets the fake (``worker/fake_synthesis.load``). Its "phonemes" object,
``{"at": seconds, "said": {spelling: "a b"}, "fail": spelling}`` ("*": every take), answers the
op ``phonemes`` for the takes of ``lexicon try`` (the spelling is read in the item id), 0.02 s
each from ``at``; without it the op is refused as by an engine image without the model. Every
launch, engine start and engine request is recorded in DIR (launches.jsonl, starts.jsonl,
generated.jsonl).
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "worker"))

from fake_synthesis import load  # noqa: E402

from fake_worker import fake_encode  # noqa: E402
from fullcast.casting.prepare import slug  # noqa: E402
from fullcast.quality.phonemes import Phoneme  # noqa: E402
from fullcast.worker import main as worker_main  # noqa: E402
from fullcast.worker import protocol, synthesis  # noqa: E402
from fullcast.worker.checks import PHONEMES_REBUILD  # noqa: E402


def record(path: Path, data: dict) -> None:
    with open(path, "a", encoding="utf-8") as handle:
        handle.write(json.dumps(data) + "\n")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--state", required=True)
    args, rest = parser.parse_known_args()
    state = Path(args.state)
    state.mkdir(parents=True, exist_ok=True)
    record(state / "launches.jsonl", {"pid": os.getpid()})
    backend_file = state / "backend.json"
    backend = load(backend_file)
    start, request = backend.start_engine, backend.request

    def logged_start(steps, max_sequences, loras):
        record(state / "starts.jsonl", {"steps": steps})
        return start(steps, max_sequences, loras)

    def logged_request(text, latents, reference_text, lora, seed, cfg):
        record(state / "generated.jsonl", {"text": text, "seed": seed})
        return request(text, latents, reference_text, lora, seed, cfg)

    backend.start_engine = logged_start
    backend.request = logged_request

    def synthesize(ctx, params):
        try:
            synthesis.synthesize(ctx, params, backend)
        except synthesis.OpFailed as exc:
            raise worker_main.OpError("failed", str(exc)) from None

    def encode_m4b(ctx, params):  # no ffmpeg here: the book is what was asked, as JSON
        record(state / "encoded.jsonl", {"items": len(params.items)})
        failing = backend_file.is_file() and json.loads(backend_file.read_text()).get(
            "encode_error"
        )
        for item in params.items:
            if failing:
                ctx.item_error(item.id, "failed", "ffmpeg failed")
                continue
            ctx.result(item.id, fake_encode(ctx, item))

    def phonemes(ctx, params):
        chosen = (
            json.loads(backend_file.read_text(encoding="utf-8")) if backend_file.is_file() else {}
        )
        chosen = chosen.get("phonemes")
        if chosen is None:
            raise worker_main.OpError("not_implemented", PHONEMES_REBUILD)
        for item in params.items:
            spelling = next(s for s in chosen["said"] if f"-{slug(s)}.take" in item.id)
            if chosen.get("fail") in (spelling, "*"):
                ctx.item_error(item.id, "failed", "no phonemes\nfor this take")
                continue
            at = chosen.get("at", 0.0)
            ctx.result(item.id, protocol.PhonemesHeard(tuple(
                Phoneme(symbol, round(at + n * 0.02, 3), round(at + (n + 1) * 0.02, 3))
                for n, symbol in enumerate(chosen["said"][spelling].split()))))  # fmt: skip

    handlers = worker_main.default_handlers()
    handlers["phonemes"] = phonemes
    handlers["synthesize"] = synthesize
    handlers["encode_m4b"] = encode_m4b
    # -- music ops (lot M) --: every music op is a fake here (no ffmpeg, no real sound); its
    # scenario is the "music" object of backend.json, its values read as text
    from fake_worker import fake_music_handlers

    music = json.loads(backend_file.read_text()).get("music", {}) if backend_file.is_file() else {}
    handlers.update(fake_music_handlers({k: str(v) for k, v in music.items()}, state))
    worker_main.main(rest, handlers)


if __name__ == "__main__":
    main()
