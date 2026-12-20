"""A volume without music makes the same book as before the music: the m4b step's
fingerprint and the encode request, both taken down before the music changed the encoding."""

import dataclasses
import json
import os
from pathlib import Path

import pytest

from check_builder import clean_chapter, french_project
from fullcast import produce
from fullcast.assembly import m4b
from fullcast.worker.protocol import EncodeItem
from test_generate import Engine
from test_produce import with_library

M4B_PRINT = "478a5e37bc5a394357c9f1b889005bc3"
ENCODE_REQUEST = (
    '{"bitrate_k": 96, "chapters": [{"end_ms": 24200, "start_ms": 0, "title": "Chapter 1"}, '
    '{"end_ms": 51900, "start_ms": 26200, "title": "Chapter 2"}], "cover": null, "gap": 2.0, '
    '"id": "vol01", "inputs": ["build/chapters/vol01/01.wav", "build/chapters/vol01/02.wav"], '
    '"language": "fra", "loudness": -16.0, "output": "build/m4b/vol01.m4b.part", "peak": -1.5, '
    '"tags": [{"key": "title", "value": "Oeuvre - vol01"}, {"key": "album", "value": "Oeuvre"}, '
    '{"key": "genre", "value": "Audiobook"}, {"key": "track", "value": "1"}], '
    '"work": "build/private/tmp/m4b-vol01"}'
)

# the twelve fields EncodeItem had before the music
TODAY_FIELDS = ("id", "inputs", "output", "work", "chapters", "tags", "cover", "language",
                "gap", "loudness", "peak", "bitrate_k")  # fmt: skip
FROZEN_NS = 1_700_000_000_000_000_000  # a multiple of 100 ns, as every file system keeps it
FROZEN_BYTES = b"frozen" * 64


@pytest.fixture
def frozen_work(tmp_path):
    project = french_project(tmp_path)
    clean_chapter().write(project, "vol01", "01")
    clean_chapter("Le vent tomba.").write(project, "vol01", "02")
    return with_library(project, tmp_path / "library")


@pytest.fixture
def frozen_engine(frozen_work, tmp_path):
    return Engine(frozen_work, tmp_path)


def produced(work, engine):
    produce.produce(work, "vol01", produce.Options(), session=engine.session,
                    out=lambda line: None, sleep=lambda s: None)  # fmt: skip


def fresh_run(work):
    return produce._Run(work, "vol01", produce.Options(), open_session=None,
                        out=lambda line: None, clock=lambda: 1, sleep=lambda s: None,
                        progress=produce.Progress(step="m4b"))  # fmt: skip


def frozen_volume(work, engine):
    """The test volume produced once, without music/, then what the m4b fingerprint measures
    without reading it (each chapter's audio and timeline, the book) given a fixed size and
    date. Nothing is produced after the freeze: it would write these files again."""
    produced(work, engine)
    assert not (Path(work.root) / "music").exists()
    ctx = fresh_run(work)
    files = [p for c in ctx.planned() for p in produce._chapter_audio(ctx, c["chapter"])]
    files.append(m4b.book_path(work, "vol01"))
    for path in files:
        path.write_bytes(FROZEN_BYTES)
        os.utime(path, ns=(FROZEN_NS, FROZEN_NS))
    return fresh_run(work)


def encode_request(work):
    """The book the fake engine wrote (the encode request), cut down to today's twelve
    fields, its paths made POSIX and relative to the project, written with sorted keys."""
    asked = json.loads(m4b.book_path(work, "vol01").read_text(encoding="utf-8"))
    defaults = {f.name: f.default for f in dataclasses.fields(EncodeItem)}
    for name in set(asked) - set(TODAY_FIELDS):
        value = asked[name]
        assert (list(value) if isinstance(value, list) else value) == (
            list(defaults[name]) if isinstance(defaults[name], tuple) else defaults[name]
        ), name
    root = Path(work.root)

    def relative(value):
        path = Path(value)
        return path.relative_to(root).as_posix() if path.is_absolute() else path.as_posix()

    kept = {k: asked[k] for k in TODAY_FIELDS}
    kept["inputs"] = [relative(p) for p in kept["inputs"]]
    kept["output"], kept["work"] = relative(kept["output"]), relative(kept["work"])
    if kept["cover"] is not None:
        kept["cover"] = relative(kept["cover"])
    return json.dumps(kept, sort_keys=True, ensure_ascii=False)


def test_the_m4b_fingerprint_of_a_frozen_volume(frozen_work, frozen_engine):
    ctx = frozen_volume(frozen_work, frozen_engine)
    assert produce.FINGERPRINTS["m4b"](ctx) == M4B_PRINT


def test_the_encode_request_of_a_volume_without_music(frozen_work, frozen_engine):
    produced(frozen_work, frozen_engine)
    assert encode_request(frozen_work) == ENCODE_REQUEST
