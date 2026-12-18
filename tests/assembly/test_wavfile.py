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
