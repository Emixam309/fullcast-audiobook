"""The media_probe and media_extract ops, with a fake ffprobe and ffmpeg (none run here)."""

import io
import json
from pathlib import Path

import pytest

from fullcast.worker import media_files
from fullcast.worker.main import Channel, RequestContext, Worker, default_handlers
from fullcast.worker.protocol import (
    OPS,
    Assembled,
    AssembleItem,
    Extracted,
    ExtractItem,
    MediaAssembleParams,
    MediaExtractParams,
    MediaProbe,
    MediaProbeParams,
    MediaTrack,
    from_dict,
    to_dict,
)

MEDIA_OPS = ("media_probe", "media_extract", "media_assemble")

# What ffprobe says of an invented media item: the container's title, tags and chapters are there,
# and must not come out.
PROBED = {
    "streams": [
        {"index": 0, "codec_type": "video", "codec_name": "h264", "tags": {"language": "und"}},
        {
            "index": 1,
            "codec_type": "audio",
            "codec_name": "aac",
            "channels": 2,
            "duration": "1430.500000",
            "tags": {"language": "eng", "title": "Dub"},
        },
        {
            "index": 2,
            "codec_type": "audio",
            "codec_name": "opus",
            "channels": 6,
            "tags": {"language": "fra", "DURATION": "00:23:50.250000000"},
        },
        {
            "index": 3,
            "codec_type": "subtitle",
            "codec_name": "ass",
            "tags": {"language": "eng", "title": "Full"},
        },
        {"index": 4, "codec_type": "attachment", "codec_name": "ttf"},
    ],
    "format": {
        "duration": "1430.560000",
        "tags": {"title": "Secret Media item Title", "comment": "Secret Tag"},
    },
    "chapters": [{"id": 0, "tags": {"title": "Secret Chapter"}}],
}


class Sink(io.BytesIO):
    def messages(self) -> list[dict]:
        return [json.loads(line) for line in self.getvalue().splitlines()]


def context(root: Path, cancel_after: int | None = None):
    sink = Sink()
    ctx = RequestContext(Worker(Channel(io.BytesIO(), sink), {}, root=root), "r1")
    if cancel_after is not None:
        sent = ctx.result

        def result(item, data):
            sent(item, data)
            if ctx.count >= cancel_after:
                ctx.cancel.set()

        ctx.result = result
    return ctx, sink


def of(sink: Sink, kind: str) -> list[dict]:
    return [m for m in sink.messages() if m["type"] == kind]


class FakeRun:
    """Records each command. ffprobe answers ``probed`` (or its ``code``); ffmpeg writes its
    last argument, the output file, unless it fails."""

    def __init__(self, probed=None, code=0, error=b"", audio=None):
        self.probed = PROBED if probed is None else probed
        self.code, self.error, self.calls = code, error, []
        self.audio = audio or {
            "streams": [
                {"codec_type": "audio", "sample_rate": "48000", "channels": 2, "duration": "12.5"}
            ],  # fmt: skip
            "format": {"duration": "12.5"},
        }

    def __call__(self, argv):
        self.calls.append(list(argv))
        if self.code:
            return self.code, b"", self.error
        if argv[0] == "ffprobe":
            output = Path(argv[-1])
            answer = self.audio if output.suffix == ".flac" else self.probed
            return 0, json.dumps(answer).encode(), b""
        Path(argv[-1]).write_bytes(b"data")
        return 0, b"", b""


def media_item(root: Path, name: str = "ep01.mkv") -> str:
    (root / "in").mkdir(exist_ok=True)
    (root / "in" / name).write_bytes(b"x")
    return f"in/{name}"


# -- protocol --------------------------------------------------------------------------------


def test_the_media_ops_are_in_the_protocol_and_need_no_gpu():
    for name in MEDIA_OPS:
        assert name in OPS and not OPS[name].gpu
        assert name in default_handlers()
    params = MediaExtractParams((ExtractItem("a", "x.mkv", 1, "audio", "a.flac"),))
    assert [OPS["media_extract"].key(i) for i in OPS["media_extract"].items(params)] == ["a"]
    assert OPS["media_probe"].items(MediaProbeParams(("x.mkv",))) == ("x.mkv",)


@pytest.mark.parametrize(
    ("cls", "value"),
    [
        (MediaProbeParams, MediaProbeParams(("a.mkv", "b.mkv"))),
        (MediaProbe, MediaProbe(12.5, (MediaTrack(1, "audio", "aac", "eng", "", 2, 12.5),))),
        (MediaExtractParams, MediaExtractParams((ExtractItem("a", "x", 2, "subtitle", "s.ass"),))),
        (Extracted, Extracted("a.flac", 12.5, 48000, 2)),
        (
            MediaAssembleParams,
            MediaAssembleParams((AssembleItem("e", ("a", "b"), (0.0, 290.0), "o", True),)),
        ),
        (Assembled, Assembled("o.flac", 3.0, 48000, 1, 0.1, (-20.0, -100.0))),
    ],
)
def test_the_media_payloads_round_trip_through_json(cls, value):
    assert from_dict(cls, json.loads(json.dumps(to_dict(value)))) == value


# -- media_probe -----------------------------------------------------------------------------


def test_probe_gives_the_tracks_and_nothing_of_the_container(tmp_path):
    ctx, sink = context(tmp_path)
    run = FakeRun()
    name = media_item(tmp_path)
    media_files.media_probe(ctx, MediaProbeParams((name,)), run=run)
    (result,) = of(sink, "result")
    assert result["item"] == name
    probe = from_dict(MediaProbe, result["data"])
    assert probe.seconds == 1430.56
    assert probe.tracks == (
        MediaTrack(0, "video", "h264", "und", "", 0, 1430.56),
        MediaTrack(1, "audio", "aac", "eng", "Dub", 2, 1430.5),
        MediaTrack(2, "audio", "opus", "fra", "", 6, 1430.25),
        MediaTrack(3, "subtitle", "ass", "eng", "Full", 0, 1430.56),
        MediaTrack(4, "other", "ttf", "", "", 0, 1430.56),
    )
    assert "Secret" not in sink.getvalue().decode()
    (argv,) = run.calls
    assert argv[0] == "ffprobe" and "-show_chapters" in argv
    assert argv[-1] == str(tmp_path / name)


def test_probe_fails_a_missing_file_alone(tmp_path):
    ctx, sink = context(tmp_path)
    media_files.media_probe(
        ctx, MediaProbeParams(("in/gone.mkv", media_item(tmp_path))), run=FakeRun()
    )
    (error,) = of(sink, "item_error")
    assert error["item"] == "in/gone.mkv" and error["code"] == "missing_file"
    assert [r["item"] for r in of(sink, "result")] == ["in/ep01.mkv"]


def test_probe_fails_an_item_alone_with_the_programs_message(tmp_path):
    ctx, sink = context(tmp_path)
    run = FakeRun(code=1, error=b"in/ep01.mkv: Invalid data found")
    media_files.media_probe(ctx, MediaProbeParams((media_item(tmp_path),)), run=run)
    (error,) = of(sink, "item_error")
    assert error["code"] == "failed" and "Invalid data found" in error["message"]
    assert of(sink, "done") == [] and of(sink, "error") == []


def test_probe_fails_an_unreadable_answer_alone(tmp_path):
    ctx, sink = context(tmp_path)
    run = FakeRun(probed=["not", "an", "answer"])
    media_files.media_probe(ctx, MediaProbeParams((media_item(tmp_path),)), run=run)
    assert [e["code"] for e in of(sink, "item_error")] == ["failed"]


def test_probe_stops_between_two_files_when_cancelled(tmp_path):
    ctx, sink = context(tmp_path, cancel_after=1)
    files = (media_item(tmp_path, "a.mkv"), media_item(tmp_path, "b.mkv"))
    run = FakeRun()
    media_files.media_probe(ctx, MediaProbeParams(files), run=run)
    assert [r["item"] for r in of(sink, "result")] == ["in/a.mkv"]
    assert len(run.calls) == 1


def test_probe_gives_the_times_of_the_chapters_never_a_title(tmp_path):
    answer = {
        "streams": [{"index": 0, "codec_type": "audio", "codec_name": "aac"}],
        "chapters": [
            {"start_time": "0.000000", "end_time": "12.5", "tags": {"title": "Secret"}},
            {"start_time": "12.5", "end_time": "30", "tags": {"title": "Secret"}},
            {"start_time": "nan", "end_time": "31"},
        ],
        "format": {"duration": "30"},
    }
    probe = media_files.parse_probe(json.dumps(answer).encode())
    assert probe.chapters == ((0.0, 12.5), (12.5, 30.0))
    assert "Secret" not in json.dumps(to_dict(probe))
    assert from_dict(MediaProbe, json.loads(json.dumps(to_dict(probe)))) == probe


# -- media_extract ---------------------------------------------------------------------------


def test_a_window_is_cut_before_the_input_and_no_tag_or_chapter_is_copied():
    whole = ExtractItem("a", "in.m4b", 1, "audio", "out.flac")
    part = ExtractItem("a", "in.m4b", 1, "audio", "out.flac", 20.0, 45.5)
    plain = media_files.extract_args(whole, "in.m4b", "out.flac")
    cut = media_files.extract_args(part, "in.m4b", "out.flac")
    assert "-ss" not in plain and "-t" not in plain
    assert cut[cut.index("-i") - 4 : cut.index("-i")] == ["-ss", "20.000", "-t", "25.500"]
    for args in (plain, cut):
        assert args[args.index("-map_metadata") + 1] == "-1"
        assert args[args.index("-map_chapters") + 1] == "-1"


def test_an_audio_track_is_extracted_as_flac_without_resampling(tmp_path):
    ctx, sink = context(tmp_path)
    run = FakeRun()
    item = ExtractItem("mix", media_item(tmp_path), 2, "audio", "build/media/mix.flac")
    media_files.media_extract(ctx, MediaExtractParams((item,)), run=run)
    (result,) = of(sink, "result")
    assert from_dict(Extracted, result["data"]) == Extracted("build/media/mix.flac", 12.5, 48000, 2)
    ffmpeg, ffprobe = run.calls
    assert ffmpeg[0] == "ffmpeg"
    assert ffmpeg[ffmpeg.index("-map") + 1] == "0:2"
    assert ffmpeg[ffmpeg.index("-c:a") + 1] == "flac"
    assert not {"-ar", "-ac", "-af"} & set(ffmpeg)
    assert ffprobe[0] == "ffprobe"
    assert (tmp_path / "build/media/mix.flac").read_bytes() == b"data"
    assert [p.name for p in (tmp_path / "build/media").iterdir()] == ["mix.flac"]


def test_a_subtitle_track_is_copied_in_its_own_format(tmp_path):
    ctx, sink = context(tmp_path)
    run = FakeRun()
    output = "build/private/media/subtitles/3.ass"
    item = ExtractItem("subs", media_item(tmp_path), 3, "subtitle", output)
    media_files.media_extract(ctx, MediaExtractParams((item,)), run=run)
    (result,) = of(sink, "result")
    assert from_dict(Extracted, result["data"]) == Extracted(output, 0.0, 0, 0)
    (ffmpeg,) = run.calls
    assert ffmpeg[ffmpeg.index("-map") + 1] == "0:3"
    assert ffmpeg[ffmpeg.index("-c:s") + 1] == "copy"
    assert Path(ffmpeg[-1]).suffix == ".ass"
    assert (tmp_path / output).read_bytes() == b"data"


def test_extract_refuses_an_output_outside_the_project(tmp_path):
    root = tmp_path / "work"
    root.mkdir()
    ctx, sink = context(root)
    run = FakeRun()
    item = ExtractItem("mix", media_item(root), 1, "audio", str(tmp_path / "elsewhere.flac"))
    media_files.media_extract(ctx, MediaExtractParams((item,)), run=run)
    (error,) = of(sink, "item_error")
    assert error["code"] == "bad_request" and run.calls == []


def test_extract_refuses_an_unknown_kind(tmp_path):
    ctx, sink = context(tmp_path)
    item = ExtractItem("v", media_item(tmp_path), 0, "video", "build/v.mkv")
    media_files.media_extract(ctx, MediaExtractParams((item,)), run=FakeRun())
    assert [e["code"] for e in of(sink, "item_error")] == ["bad_request"]


def test_extract_fails_a_missing_source_or_a_failed_program_for_that_item_alone(tmp_path):
    ctx, sink = context(tmp_path)
    items = (
        ExtractItem("gone", "in/gone.mkv", 1, "audio", "build/gone.flac"),
        ExtractItem("bad", media_item(tmp_path), 1, "audio", "build/bad.flac"),
    )
    run = FakeRun(code=1, error=b"Stream map '0:1' matches no streams")
    media_files.media_extract(ctx, MediaExtractParams(items), run=run)
    errors = {e["item"]: e for e in of(sink, "item_error")}
    assert errors["gone"]["code"] == "missing_file"
    assert errors["bad"]["code"] == "failed" and "matches no streams" in errors["bad"]["message"]
    assert not (tmp_path / "build").exists() or list((tmp_path / "build").iterdir()) == []


def test_extract_stops_between_two_items_when_cancelled(tmp_path):
    ctx, sink = context(tmp_path, cancel_after=1)
    source = media_item(tmp_path)
    items = tuple(ExtractItem(f"s{i}", source, 3, "subtitle", f"build/{i}.ass") for i in range(3))
    run = FakeRun()
    media_files.media_extract(ctx, MediaExtractParams(items), run=run)
    assert [r["item"] for r in of(sink, "result")] == ["s0"]
    assert len(run.calls) == 1
