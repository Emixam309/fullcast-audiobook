"""The encode_m4b op: its ffmpeg commands, its metadata file and its handler (no ffmpeg here)."""

import io
import json
import threading

import pytest

from fullcast.engine.wav import info, wav_header
from fullcast.worker import m4b_encode
from fullcast.worker.main import Channel, RequestContext, Worker
from fullcast.worker.protocol import (
    OPS,
    ChapterMark,
    Encoded,
    EncodeItem,
    EncodeParams,
    MetaTag,
    from_dict,
    to_dict,
)

RATE = 8000


class Sink(io.BytesIO):
    def messages(self) -> list[dict]:
        return [json.loads(line) for line in self.getvalue().splitlines()]


@pytest.fixture
def worker(tmp_path):
    sink = Sink()
    return Worker(Channel(io.BytesIO(), sink), {}, root=tmp_path), sink


def chapter_wav(path, seconds):
    count = int(seconds * RATE)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(wav_header(count, RATE) + b"\0" * (4 * count))


def item(**changes):
    base = dict(
        id="vol01",
        inputs=("build/chapters/vol01/01.wav", "build/chapters/vol01/02.wav"),
        output="build/m4b/vol01.m4b.part",
        work="build/private/tmp/m4b-vol01",
        chapters=(ChapterMark("One", 0, 1000), ChapterMark("Two", 3000, 4500)),
        tags=(MetaTag("title", "Orchard - vol01"), MetaTag("artist", "Someone")),
        language="eng",
    )
    return EncodeItem(**{**base, **changes})


class FakeFfmpeg:
    """Records each command; the encode writes the output file named after ``-f ipod``."""

    def __init__(self, measured="-23.0", fail=None, on_encode=None):
        self.calls = []
        self.measured = measured
        self.fail = fail
        self.on_encode = on_encode

    def __call__(self, args, on_progress, cancelled):
        self.calls.append(list(args))
        on_progress(1.0)
        if self.fail == len(self.calls):
            return 1, "Error while encoding: something broke"
        if "null" in args:  # the measure
            summary = "[Parsed_ebur128_0] Summary:\n  Integrated loudness:\n"
            return 0, summary + f"    I: {self.measured} LUFS\n"
        if self.on_encode is not None and self.on_encode() is None:
            return None, ""  # cancelled
        out = args[-1]
        with open(out, "wb") as handle:
            handle.write(b"m4b")
        return 0, ""


def run(worker, items, ffmpeg):
    w, sink = worker
    ctx = RequestContext(w, "r1")
    m4b_encode.encode_m4b(ctx, EncodeParams(tuple(items)), run=ffmpeg)
    return {m["item"]: m for m in sink.messages() if m["type"] in ("result", "item_error")}, ctx


def test_the_op_needs_no_gpu_and_round_trips():
    assert OPS["encode_m4b"].params is EncodeParams and not OPS["encode_m4b"].gpu
    params = EncodeParams((item(cover="covers/vol01.jpg"),))
    assert from_dict(EncodeParams, json.loads(json.dumps(to_dict(params)))) == params


def test_the_worker_serves_the_op():
    from fullcast.worker.main import default_handlers

    assert set(default_handlers()) == set(OPS)
    assert default_handlers()["encode_m4b"].__name__ == "encode_m4b"


def test_metadata_file_escapes_its_values_and_lists_the_chapters():
    text = m4b_encode.metadata_text(
        (MetaTag("title", "A=B; #1 \\ end\nnext"),), (ChapterMark("Ch = 1", 0, 1500),)
    )
    lines = text.splitlines()
    assert lines[0] == ";FFMETADATA1"
    assert "title=A\\=B\\; \\#1 \\\\ end\\" in lines and "next" in lines
    assert lines[-5:] == ["[CHAPTER]", "TIMEBASE=1/1000", "START=0", "END=1500", "title=Ch \\= 1"]


def test_the_encode_command_names_its_muxer_and_maps_chapters_tags_and_cover():
    args = m4b_encode.encode_args(item(cover="covers/vol01.png"), "list.txt", "meta.txt",
                                  "cover.png", "out.part", gain_db=7.0)  # fmt: skip
    joined = " ".join(args)
    assert args[-3:-1] == ["-f", "ipod"] and args[-1] == "out.part"
    assert "-map_metadata 1 -map_chapters 1" in joined
    assert "-map 0:a" in joined and "-map 2:v" in joined
    assert "-disposition:v:0 attached_pic" in joined and "-c:v mjpeg" in joined
    assert "-c:a aac -b:a 96k -ac 1" in joined
    assert "-metadata:s:a:0 language=eng" in joined
    assert "volume=7.000dB,alimiter=limit=" in joined
    assert "-progress pipe:1" in joined


def test_the_measure_logs_frames_at_a_level_ffmpeg_4_4_knows():
    # framelog=quiet does not exist in the image's ffmpeg 4.4.2: the measure failed at once.
    # verbose keeps the frame lines out of the error output, the summary in it.
    assert "ebur128=framelog=verbose" in m4b_encode.measure_args("list.txt")


def test_a_jpeg_cover_is_copied_and_no_cover_maps_audio_only():
    with_jpeg = " ".join(m4b_encode.encode_args(item(), "l", "m", "c.jpg", "o", gain_db=0.0))
    assert "-c:v copy" in with_jpeg
    without = " ".join(m4b_encode.encode_args(item(), "l", "m", None, "o", gain_db=0.0))
    assert "-map 2:v" not in without and "attached_pic" not in without


def test_the_integrated_loudness_is_read_from_the_last_summary():
    text = "I: -30.0 LUFS\nsomething\n  I:   -18.4 LUFS\n  LRA: 3 LU\n"
    assert m4b_encode.integrated_loudness(text) == -18.4
    assert m4b_encode.integrated_loudness("no measure") is None


def test_the_book_is_measured_then_encoded_with_silence_between_chapters(worker, tmp_path):
    chapter_wav(tmp_path / "build/chapters/vol01/01.wav", 1.0)
    chapter_wav(tmp_path / "build/chapters/vol01/02.wav", 1.5)
    seen = {}

    def keep_lists():
        work = tmp_path / "build/private/tmp/m4b-vol01"
        seen["list"] = (work / "inputs.txt").read_text(encoding="utf-8")
        seen["meta"] = (work / "metadata.txt").read_text(encoding="utf-8")
        seen["gap"] = info(work / "gap.wav")
        return True

    ffmpeg = FakeFfmpeg(measured="-20.5", on_encode=keep_lists)
    results, _ = run(worker, [item()], ffmpeg)
    data = from_dict(Encoded, results["vol01"]["data"])
    assert data.measured_lufs == -20.5 and data.gain_db == pytest.approx(4.5)
    assert data.size == 3 and data.output == "build/m4b/vol01.m4b.part"
    measure, encode = ffmpeg.calls
    assert "ebur128" in " ".join(measure)
    files = [line for line in seen["list"].splitlines() if line.startswith("file")]
    assert [f.rsplit("/", 1)[-1] for f in files] == ["01.wav'", "gap.wav'", "02.wav'"]
    assert seen["gap"] == (RATE, 2 * RATE)
    assert "title=Two" in seen["meta"]
    assert not (tmp_path / "build/private/tmp/m4b-vol01").exists()  # titles do not stay


def test_refusals_fail_their_own_item(worker, tmp_path):
    chapter_wav(tmp_path / "build/chapters/vol01/01.wav", 1.0)
    chapter_wav(tmp_path / "build/chapters/vol01/02.wav", 1.0)
    outside = item(id="out", output="../elsewhere.m4b")
    missing = item(id="gone", inputs=("build/chapters/vol01/09.wav",))
    results, _ = run(worker, [outside, missing], FakeFfmpeg())
    assert results["out"]["code"] == "bad_request"
    assert results["gone"]["code"] == "missing_file"


def test_an_ffmpeg_failure_fails_the_item_with_its_last_words(worker, tmp_path):
    chapter_wav(tmp_path / "build/chapters/vol01/01.wav", 1.0)
    chapter_wav(tmp_path / "build/chapters/vol01/02.wav", 1.0)
    results, _ = run(worker, [item()], FakeFfmpeg(fail=2))
    assert results["vol01"]["code"] == "failed"
    assert "something broke" in results["vol01"]["message"]
    assert not (tmp_path / "build/private/tmp/m4b-vol01").exists()


def test_a_cancelled_encode_gives_no_result(worker, tmp_path):
    chapter_wav(tmp_path / "build/chapters/vol01/01.wav", 1.0)
    chapter_wav(tmp_path / "build/chapters/vol01/02.wav", 1.0)
    results, _ = run(worker, [item()], FakeFfmpeg(on_encode=lambda: None))
    assert results == {}
    assert not (tmp_path / "build/m4b/vol01.m4b.part").exists()


def test_running_ffmpeg_reports_progress_and_stops_on_cancel(tmp_path):
    # the real runner, on a stand-in program that prints ffmpeg's progress lines then waits
    import sys

    script = tmp_path / "slow.py"
    script.write_text(
        "import sys, time\n"
        "print('out_time_us=1500000', flush=True)\n"
        "print('progress=continue', flush=True)\n"
        "sys.stderr.write('last words\\n'); sys.stderr.flush()\n"
        "time.sleep(60)\n",
        encoding="utf-8",
    )
    seen = []
    stop = threading.Event()

    def progress(seconds):
        seen.append(seconds)
        stop.set()

    code, _ = m4b_encode.run_ffmpeg([sys.executable, str(script)], progress, stop.is_set)
    assert code is None and seen[0] == 1.5
