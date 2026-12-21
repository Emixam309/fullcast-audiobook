"""encode_m4b with the music fields: the mono calls kept to the letter, the stereo graph, and
the gain of the voice alone (no ffmpeg here)."""

import io
import json
import struct

import pytest

from fullcast.engine.wav import wav_header
from fullcast.worker import m4b_encode
from fullcast.worker.main import Channel, RequestContext, Worker
from fullcast.worker.protocol import ChapterMark, EncodeItem, EncodeParams, MetaTag

RATE = 8000
VOICES = ("build/chapters/vol01/01.wav", "build/chapters/vol01/02.wav")
MIX = "build/chapters/vol01/01.mix.flac"

# taken down on the code before the music fields, with ``FakeFfmpeg`` measuring -23.0 LUFS
MONO_CALLS = [
    ["ffmpeg", "-hide_banner", "-nostdin", "-nostats", "-progress", "pipe:1", "-f", "concat",
     "-safe", "0", "-i", "<root>/build/private/tmp/m4b-vol01/inputs.txt",
     "-af", "ebur128=framelog=verbose", "-f", "null", "-"],
    ["ffmpeg", "-hide_banner", "-nostdin", "-nostats", "-v", "error", "-y", "-progress",
     "pipe:1", "-f", "concat", "-safe", "0", "-i", "<root>/build/private/tmp/m4b-vol01/inputs.txt",
     "-f", "ffmetadata", "-i", "<root>/build/private/tmp/m4b-vol01/metadata.txt",
     "-map", "0:a", "-map_metadata", "1", "-map_chapters", "1",
     "-af", "volume=7.000dB,alimiter=limit=0.7943:level=false", "-c:a", "aac", "-b:a", "96k",
     "-ac", "1", "-metadata:s:a:0", "language=eng", "-movflags", "+faststart", "-f", "ipod",
     "<root>/build/m4b/vol01.m4b.part"],
]  # fmt: skip


class Sink(io.BytesIO):
    def messages(self) -> list[dict]:
        return [json.loads(line) for line in self.getvalue().splitlines()]


class FakeFfmpeg:
    """Records each command (and the concat list of a measure); writes the output."""

    def __init__(self, measured="-23.0"):
        self.calls, self.lists, self.measured = [], [], measured

    def __call__(self, args, on_progress, cancelled):
        self.calls.append(list(args))
        if "null" in args:
            listed = args[args.index("-i") + 1]
            with open(listed, encoding="utf-8") as handle:
                self.lists.append(handle.read())
            return 0, f"  Integrated loudness:\n    I: {self.measured} LUFS\n"
        with open(args[-1], "wb") as handle:
            handle.write(b"m4b")
        return 0, ""


@pytest.fixture
def root(tmp_path):
    for name, seconds in ((VOICES[0], 1.0), (VOICES[1], 1.5)):
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        count = int(seconds * RATE)
        path.write_bytes(wav_header(count, RATE) + b"\0" * (4 * count))
    (tmp_path / MIX).write_bytes(b"fLaC")
    return tmp_path


def item(**changes):
    base = dict(
        id="vol01", inputs=VOICES, output="build/m4b/vol01.m4b.part",
        work="build/private/tmp/m4b-vol01",
        chapters=(ChapterMark("One", 0, 1000), ChapterMark("Two", 3000, 4500)),
        tags=(MetaTag("title", "Orchard - vol01"),), language="eng",
    )  # fmt: skip
    return EncodeItem(**{**base, **changes})


def stereo(**changes):
    base = dict(inputs=(MIX, VOICES[1]), channels=2, rate=48000, input_channels=(2, 1),
                measure_inputs=VOICES, bitrate_k=160)  # fmt: skip
    return item(**{**base, **changes})


def run(root, items, ffmpeg):
    sink = Sink()
    ctx = RequestContext(Worker(Channel(io.BytesIO(), sink), {}, root=root), "r1")
    m4b_encode.encode_m4b(ctx, EncodeParams(tuple(items)), run=ffmpeg)
    return {m["item"]: m for m in sink.messages() if m["type"] in ("result", "item_error")}


def plain(args, root):
    out = []
    for arg in args:
        for prefix in (str(root.resolve()), str(root)):
            arg = arg.replace(prefix, "<root>")
        out.append(arg.replace("\\", "/"))
    return out


def test_default_fields_give_the_mono_calls_to_the_letter(root):
    ffmpeg = FakeFfmpeg()
    assert run(root, [item()], ffmpeg)["vol01"]["type"] == "result"
    assert [plain(c, root) for c in ffmpeg.calls] == MONO_CALLS


def test_a_stereo_book_is_measured_on_its_voices_and_gets_their_gain(root):
    ffmpeg = FakeFfmpeg(measured="-20.0")
    done = run(root, [stereo()], ffmpeg)["vol01"]
    assert done["type"] == "result" and done["data"]["gain_db"] == 4.0
    measures = [c for c in ffmpeg.calls if "null" in c]
    assert len(measures) == 1
    assert measures[0] == m4b_encode.measure_args(measures[0][measures[0].index("-i") + 1])
    listed = ffmpeg.lists[0]
    assert VOICES[0] in listed and VOICES[1] in listed and MIX not in listed
    encode = " ".join(ffmpeg.calls[-1])
    assert "volume=4.000dB,alimiter=limit=0.7943:level=false" in encode


def test_the_same_voices_give_the_same_gain_with_and_without_music(root):
    voice, music = FakeFfmpeg(measured="-21.3"), FakeFfmpeg(measured="-21.3")
    alone = run(root, [item()], voice)["vol01"]["data"]["gain_db"]
    mixed = run(root, [stereo()], music)["vol01"]["data"]["gain_db"]
    assert alone == mixed
    assert voice.lists[0] == music.lists[0]  # the very same measure list


def test_a_book_with_its_bookends_is_measured_as_the_book_without_them(root):
    # the stereo book has an opening and an ending around the text; the mono book has the text
    for name in ("build/chapters/vol01/90.mix.flac", "build/chapters/vol01/92.mix.flac"):
        (root / name).write_bytes(b"fLaC")
    marks = tuple(ChapterMark(t, 3000 * n, 3000 * n + 1000) for n, t in enumerate("OTTE"))
    with_bookends = stereo(
        inputs=("build/chapters/vol01/90.mix.flac", *VOICES, "build/chapters/vol01/92.mix.flac"),
        input_channels=(2, 1, 1, 2), gaps=(2.0, 2.0, 0.0), chapters=marks,
    )  # fmt: skip
    voice, music = FakeFfmpeg(measured="-19.5"), FakeFfmpeg(measured="-19.5")
    alone = run(root, [item()], voice)["vol01"]["data"]["gain_db"]
    mixed = run(root, [with_bookends], music)["vol01"]["data"]["gain_db"]
    assert alone == mixed
    assert voice.lists[0] == music.lists[0]


def test_the_stereo_graph_converts_each_input_and_writes_stereo_silences(root):
    ffmpeg = FakeFfmpeg()
    args = m4b_encode.stereo_args(stereo(), ["mix.flac", "voice.wav"], ["gap0.wav"],
                                  "meta.txt", "cover.jpg", "out.part", gain_db=3.0)  # fmt: skip
    graph = args[args.index("-filter_complex") + 1]
    assert graph.count("pan=stereo|c0=c0|c1=c0") == 1
    assert "[0:a]aresample=48000[a0]" in graph
    assert "[1:a]aresample=48000,pan=stereo|c0=c0|c1=c0[a1]" in graph
    assert "[a0][2:a][a1]concat=n=3:v=0:a=1" in graph
    joined = " ".join(args)
    assert "-c:a aac -b:a 160k -ac 2" in joined
    assert "-map_metadata 3 -map_chapters 3" in joined and "-map 4:v" in joined
    assert "-c:v copy -disposition:v:0 attached_pic" in joined
    assert args[-3:] == ["-f", "ipod", "out.part"]
    # the silence written for the boundary: stereo, at the book's rate
    run(root, [stereo()], ffmpeg)
    inputs = ffmpeg.calls[-1]
    assert sum(a.endswith(".wav") and "gap" in a for a in inputs) == 1


def test_a_boundary_at_zero_has_no_silence(root):
    args = m4b_encode.stereo_args(stereo(gaps=(0.0,)), ["a.flac", "b.wav"], [None],
                                  "meta.txt", None, "out.part", gain_db=0.0)  # fmt: skip
    graph = args[args.index("-filter_complex") + 1]
    assert "[a0][a1]concat=n=2:v=0:a=1" in graph


def test_the_silence_is_a_stereo_wav_at_the_rate_asked(tmp_path):
    path = tmp_path / "gap.wav"
    m4b_encode.stereo_silence(path, 0.5, 48000, 2)
    channels, rate = struct.unpack("<HI", path.read_bytes()[22:28])
    assert (channels, rate) == (2, 48000)


@pytest.mark.parametrize("changes", [{"input_channels": (2,)}, {"gaps": (2.0, 2.0)}])
def test_fields_of_the_wrong_length_are_a_bad_request(root, changes):
    ffmpeg = FakeFfmpeg()
    done = run(root, [stereo(**changes)], ffmpeg)["vol01"]
    assert done["type"] == "item_error" and done["code"] == "bad_request"
    assert ffmpeg.calls == []
