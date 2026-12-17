"""Transcripts: stored next to the take, read back, split into tokens with their word."""

from pathlib import Path

from fullcast.languages import get_language
from fullcast.quality.transcript import (
    LanguageProbability,
    Transcript,
    Word,
    heard_tokens,
    read_transcript,
    transcript_path,
    write_transcript,
)

HEARD = Transcript(
    text=" The lighthouse's lamp, blinked.",
    language="en",
    words=(
        Word(" The", 0.0, 0.2, 0.99),
        Word(" lighthouse's", 0.2, 0.9, 0.8),
        Word(" lamp,", 0.9, 1.3, 0.95),
        Word(" blinked.", 1.3, 1.8, 0.7),
    ),
    language_probs=(LanguageProbability("en", 0.93), LanguageProbability("de", 0.02)),
)


def test_stored_next_to_the_take_and_read_back(tmp_path: Path):
    take = tmp_path / "takes" / "a1b2.wav"
    take.parent.mkdir()
    path = write_transcript(take, HEARD)
    assert path == transcript_path(take) == tmp_path / "takes" / "a1b2.transcript.json"
    assert read_transcript(take) == HEARD
    assert not list(take.parent.glob("*.part"))


def test_absent_or_broken_transcript_reads_as_none(tmp_path: Path):
    take = tmp_path / "x.wav"
    assert read_transcript(take) is None
    transcript_path(take).write_text("{broken", encoding="utf-8")
    assert read_transcript(take) is None


def test_language_probability_lookup():
    assert HEARD.probability_of("en") == 0.93
    assert HEARD.probability_of("fr") == 0.0


def test_heard_tokens_keep_the_word_they_come_from():
    heard = heard_tokens(HEARD, get_language("en"))
    assert heard.tokens == ["the", "lighthouse", "s", "lamp", "blinked"]
    assert heard.word_of == [0, 1, 1, 2, 3]


def test_the_kept_take_record_holds_transcript_verdict_and_tries(tmp_path: Path):
    from fullcast.quality.transcript import read_take_record, write_take_record
    from fullcast.quality.verdict import Reason, Verdict

    take = tmp_path / "k.wav"
    verdict = Verdict(0.75, (Reason("words_missed", 2.0), Reason("voice_drift_window", 0.7)))
    write_take_record(take, HEARD, verdict, attempts=3)
    record = read_take_record(take)
    assert record.transcript == HEARD and record.verdict == verdict and record.attempts == 3
    assert read_transcript(take) == HEARD
    assert [p.name for p in tmp_path.iterdir()] == ["k.transcript.json"]  # one file, no .part


def test_a_transcript_alone_reads_as_a_record_without_verdict(tmp_path: Path):
    from fullcast.quality.transcript import read_take_record

    take = tmp_path / "t.wav"
    write_transcript(take, HEARD)
    record = read_take_record(take)
    assert record.transcript == HEARD and record.verdict is None and record.attempts == 0
