"""The host/worker message format."""

import json

import pytest

from fullcast.worker.protocol import (
    OPS,
    PROTOCOL_VERSION,
    AlignItem,
    AlignParams,
    EngineConfig,
    ProtocolError,
    SynthesizeParams,
    Take,
    TakeOutput,
    Transcript,
    Word,
    decode,
    encode,
    from_dict,
    to_dict,
)


def take(n: int, steps: int = 10) -> Take:
    return Take(
        id=f"t{n}",
        text="Hello there.",
        output=f"build/takes/t{n}.wav",
        reference="voices/a.wav",
        reference_text=None,
        seeds=(42,),
        steps=steps,
        cfg=2.0,
    )


def test_encode_is_one_versioned_line():
    line = encode("request", id="r1", op="embed", params={"files": ["a.wav"]})
    assert line.endswith(b"\n") and line.count(b"\n") == 1
    record = json.loads(line)
    assert record["v"] == PROTOCOL_VERSION and record["type"] == "request"


def test_encode_keeps_text_on_one_line_and_utf8():
    line = encode("error", id=None, code="failed", message="a\nb \u00e9\u3042")
    assert line.count(b"\n") == 1
    assert decode(line)["message"] == "a\nb \u00e9\u3042"


@pytest.mark.parametrize(
    "line",
    [b"hello", b"[1]", b'{"type": "ready"}', b'{"v": 99, "type": "ready"}', b'{"v": 1}', b"\xff"],
)
def test_decode_refuses_anything_else(line):
    with pytest.raises(ProtocolError):
        decode(line)


def test_decode_limits_types():
    with pytest.raises(ProtocolError):
        decode(encode("heartbeat"), allowed=("ready",))


def test_params_round_trip_through_json():
    params = SynthesizeParams(EngineConfig(steps=16, max_sequences=6), (take(1), take(2)))
    data = json.loads(json.dumps(to_dict(params)))
    assert from_dict(SynthesizeParams, data) == params


def test_results_round_trip():
    transcript = Transcript("hi", "en", (Word("hi", 0.0, 0.5, 0.9),))
    assert from_dict(Transcript, json.loads(json.dumps(to_dict(transcript)))) == transcript
    assert from_dict(TakeOutput, {"output": "a.wav", "duration_s": 2, "sample_rate": 48000}) == (
        TakeOutput("a.wav", 2.0, 48000)
    )


@pytest.mark.parametrize(
    "data",
    [
        {"output": "a.wav", "duration_s": 1.0},
        {"output": "a.wav", "duration_s": 1.0, "sample_rate": "x"},
        {"output": "a.wav", "duration_s": True, "sample_rate": 1},
        {"output": "a.wav", "duration_s": 1.0, "sample_rate": 1, "extra": 1},
        ["not", "an", "object"],
    ],
)
def test_from_dict_checks_fields(data):
    with pytest.raises(ProtocolError):
        from_dict(TakeOutput, data)


# -- music ops (lot M) --
MUSIC_OPS = {
    "music_probe",
    "music_decode",
    "music_render",
    "music_fingerprint",
    "music_recognize",
    "music_beats",
    "music_analyze",
    "music_candidates",
    "music_splice",
    "music_structure",
    "music_vocals",
    "music_excerpt",
    "music_align",
    "music_hints",
    "music_instruments",
    "music_variants",
    "music_moods",
}
MUSIC_NO_GPU = {
    "music_probe",
    "music_decode",
    "music_render",
    "music_fingerprint",
    "music_recognize",
    "music_analyze",
    "music_candidates",
    "music_splice",
    "music_vocals",
    "music_excerpt",
    "music_align",
    "music_hints",
    "music_variants",
    "music_moods",
}


def test_every_op_has_items_and_keys():
    params = AlignParams((AlignItem("a", "x.wav", "t"), AlignItem("b", "y.wav", "u")))
    spec = OPS["align_text"]
    assert [spec.key(i) for i in spec.items(params)] == ["a", "b"]
    assert spec.with_items(params, spec.items(params)[1:]).items == (params.items[1],)
    assert set(OPS) == {
        "synthesize",
        "transcribe",
        "align_text",
        "embed",
        "cut_audio",
        "encode_m4b",
        "probe",
        "media_probe",
        "media_extract",
        "media_assemble",
        "separate",
        "media_transcribe",
        "media_clips",
        "media_voices",
        "media_recordings",
        "media_join",
        "media_train_lora",
        "media_emotion",
        "force_words",
        "phonemes",
        "voice_distances",
    } | MUSIC_OPS  # fmt: skip


def test_only_the_audio_cut_and_the_encode_need_no_gpu():
    # a no-GPU op runs without the GPU lock (session.py); every other op takes it
    assert {name for name, spec in OPS.items() if not spec.gpu} == {
        "cut_audio",
        "encode_m4b",
        "media_probe",
        "media_extract",
        "media_assemble",
        "media_voices",
        "media_recordings",
        "media_join",
    } | MUSIC_NO_GPU


def test_a_take_output_carries_the_verdict_of_the_kept_take():
    from fullcast.quality.verdict import Reason, Verdict
    from fullcast.worker.protocol import TakeOutput, from_dict, to_dict

    out = TakeOutput("build/a.wav", 1.5, 48000, Verdict(0.6, (Reason("cut_end", -4.0),)), 3)
    assert from_dict(TakeOutput, to_dict(out)) == out
    assert (
        from_dict(TakeOutput, {"output": "a.wav", "duration_s": 1.0, "sample_rate": 8000}).verdict
        is None
    )


def test_every_phase_the_worker_sends_is_a_phase_of_the_protocol():
    import re
    from pathlib import Path

    from fullcast.worker import protocol

    source = Path(protocol.__file__).with_name("synthesis.py").read_text(encoding="utf-8")
    sent = set(re.findall(r'"(loading|starting|working)"', source))
    assert sent and sent <= set(protocol.PHASES) and "starting" in protocol.PHASES
