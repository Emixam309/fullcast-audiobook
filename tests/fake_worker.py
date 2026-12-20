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
    worker_main.main(rest, handlers)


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


if __name__ == "__main__":
    main()
