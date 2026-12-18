"""Float WAV files read and written with the standard library (takes, chapters, extracts)."""

from array import array

import pytest

from fullcast.engine import wav

SAMPLES = array("f", [0.0, 0.5, -0.25, 1e-7, -1.0])


def test_a_take_written_by_the_worker_is_read_on_the_host(tmp_path):
    np = pytest.importorskip("numpy")
    path = tmp_path / "t.wav"
    path.write_bytes(wav.wav_bytes(np.array(SAMPLES, dtype=np.float32), 24000))
    samples, rate = wav.read_samples(path)
    assert rate == 24000 and samples == SAMPLES


def test_a_streamed_file_has_the_same_bytes_as_one_written_at_once(tmp_path):
    np = pytest.importorskip("numpy")
    path = tmp_path / "c.wav"
    with wav.WavWriter(path, 48000) as out:
        out.write(SAMPLES[:2])
        out.write_silence(3)
        out.write(SAMPLES[2:])
    whole = array("f", [*SAMPLES[:2], 0.0, 0.0, 0.0, *SAMPLES[2:]])
    assert path.read_bytes() == wav.wav_bytes(np.array(whole, dtype=np.float32), 48000)
    assert not list(tmp_path.glob("*.part"))


def test_a_stream_that_fails_leaves_no_file(tmp_path):
    path = tmp_path / "c.wav"
    with pytest.raises(RuntimeError), wav.WavWriter(path, 48000) as out:
        out.write(SAMPLES)
        raise RuntimeError("stop")
    assert not path.exists() and not list(tmp_path.iterdir())


def test_a_stretch_of_a_file_is_read_without_the_rest(tmp_path):
    path = tmp_path / "c.wav"
    with wav.WavWriter(path, 16000) as out:
        out.write(SAMPLES)
    assert wav.read_range(path, 1, 3) == SAMPLES[1:3]
    assert wav.read_range(path, -5, 99) == SAMPLES
    assert wav.info(path) == (16000, len(SAMPLES))


def test_a_file_that_is_not_mono_float_is_refused(tmp_path):
    path = tmp_path / "pcm.wav"
    header = wav.wav_header(0, 16000).replace(b"\x03\x00\x01\x00", b"\x01\x00\x01\x00", 1)
    path.write_bytes(header)
    with pytest.raises(ValueError):
        wav.read_samples(path)


def test_a_truncated_take_is_refused_with_its_name(tmp_path):
    # a take cut short on disk was put in the chapter silently short
    path = tmp_path / "cut.wav"
    with wav.WavWriter(path, 16000) as out:
        out.write(SAMPLES)
    path.write_bytes(path.read_bytes()[:-8])
    with pytest.raises(ValueError, match="cut.wav"):
        wav.read_samples(path)
    with pytest.raises(ValueError, match="cut.wav"):
        wav.info(path)


def test_a_malformed_format_chunk_is_a_value_error_with_its_name(tmp_path):
    # struct.error escaped the callers, which catch OSError and ValueError
    path = tmp_path / "bad.wav"
    path.write_bytes(
        b"RIFF" + bytes(4) + b"WAVE" + b"fmt " + (2).to_bytes(4, "little") + b"\x03\x00"
    )
    with pytest.raises(ValueError, match="bad.wav"):
        wav.info(path)


def test_a_file_too_long_for_riff_is_refused_before_writing(tmp_path, monkeypatch):
    # 32-bit RIFF sizes overflow near 6.2 h of float32 at 48 kHz: refused, not raised at the end
    monkeypatch.setattr(wav, "MAX_SAMPLES", 4)
    path = tmp_path / "long.wav"
    with pytest.raises(ValueError, match="too long"):
        wav.WavWriter(path, 16000, planned=5)
    assert not list(tmp_path.iterdir())
    with pytest.raises(ValueError, match="too long"), wav.WavWriter(path, 16000) as out:
        out.write(SAMPLES)
    assert not list(tmp_path.iterdir())


def test_a_failure_while_finishing_leaves_no_part_file(tmp_path, monkeypatch):
    path = tmp_path / "c.wav"

    def refuse(src, dst):
        raise OSError("disk gone")

    monkeypatch.setattr(wav.os, "replace", refuse)
    with pytest.raises(OSError), wav.WavWriter(path, 16000) as out:
        out.write(SAMPLES)
    assert not list(tmp_path.iterdir())


def test_a_stretch_is_read_in_blocks(tmp_path):
    path = tmp_path / "c.wav"
    with wav.WavWriter(path, 16000) as out:
        out.write(SAMPLES)
    blocks = list(wav.iter_range(path, 1, 5, block=2))
    assert [len(b) for b in blocks] == [2, 2]
    assert array("f", [x for b in blocks for x in b]) == SAMPLES[1:5]


def test_more_samples_than_planned_are_refused(tmp_path):
    path = tmp_path / "c.wav"
    with pytest.raises(ValueError, match="planned"), wav.WavWriter(path, 16000, planned=3) as out:
        out.write(SAMPLES)
    assert not list(tmp_path.iterdir())
