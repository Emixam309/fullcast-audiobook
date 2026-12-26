"""The window of each line of a speaker, the lines it belongs to, and the flags of a clip."""

from __future__ import annotations

import dataclasses

from fullcast.media.config import ClipSettings, MediaItemRef
from fullcast.scout.clips import (
    Clip,
    ClipText,
    Unit,
    clip_flags,
    drop_doubles,
    overlap_seconds,
    unit_row,
    windows,
)
from fullcast.scout.speakers import Row, Table
from fullcast.worker.protocol import ClipMade
from media_builder import add_source, media_project

MARGIN = 0.4


def test_a_line_between_two_lines_of_others_runs_into_neither():
    units = [
        Unit("u1", 9.0, 10.2, ("Brann",)),
        Unit("u2", 10.0, 12.0, ("Ilse",)),
        Unit("u3", 11.9, 13.0, ("Brann",)),
    ]
    [(unit, a, b)] = windows(units, {"u2"}, MARGIN)
    assert unit.id == "u2" and (a, b) == (10.2, 11.9)


def test_a_shared_line_and_a_sign_bound_but_give_no_window():
    units = [
        Unit("shared", 20.0, 21.0, ("Ilse", "Brann")),
        Unit("u1", 21.1, 22.0, ("Ilse",)),
        Unit("sign", 22.2, 23.0, ()),
    ]
    found = windows(units, {"u1"}, MARGIN)
    assert [(u.id, a, b) for u, a, b in found] == [("u1", 21.0, 22.2)]


def test_a_source_of_one_voice_has_no_bound():
    units = [Unit("u1", 1.0, 2.0, ("Reader",)), Unit("u2", 2.1, 3.0, ("Reader",))]
    found = windows(units, {"u1", "u2"}, MARGIN)
    assert [(a, b) for _, a, b in found] == [(0.6, 2.4), (1.7, 3.4)]


def test_overlap_counts_the_seconds_other_speakers_cover():
    units = [
        Unit("u1", 1.0, 3.0, ("Ilse",)),
        Unit("u2", 2.5, 4.0, ("Brann",)),
        Unit("u3", 0.0, 1.5, ("Ilse",)),  # the same speaker: no overlap
    ]
    assert overlap_seconds(units[0], units) == 0.5


def test_a_shared_line_belongs_to_no_line(tmp_path):
    project = media_project(tmp_path)
    config = add_source(project, "serie-s1", codes=("e01",), volumes=("vol01",))
    table = Table((Row("spk-0001", "serie-s1", "Ilse"),), "")
    ref = MediaItemRef("serie-s1", "e01")
    assert unit_row(project, config, table, ref, Unit("u", 1, 2, ("Ilse",))).id == "spk-0001"
    assert unit_row(project, config, table, ref, Unit("u", 1, 2, ("Ilse", "Brann"))) is None
    off = Table((Row("spk-0001", "serie-s1", "Ilse", use="no"),), "")
    assert unit_row(project, config, off, ref, Unit("u", 1, 2, ("Ilse",))) is None


def _made(**values) -> ClipMade:
    base = {
        "id": "serie-s1_e01_0000100", "unit": "u", "file": "f", "bytes": 1, "sha256": "x",
        "start": 1.0, "seconds": 2.0, "lead": 0.15, "tail": 0.35, "edge_db": -50.0,
        "db": -20.0, "f0": 150.0, "f0_high": 200.0, "voiced": 0.6, "centroid": 1500.0,
        "flatness": 0.1, "clipping": 0.0, "floor_db": -60.0, "word_prob_min": 0.9,
        "agreement": 1.0, "lang_prob": 0.95, "text_source": "heard", "text": "", "heard": "",
    }  # fmt: skip
    return ClipMade(**{**base, **values})


def test_flags_follow_the_settings():
    settings = ClipSettings()
    assert clip_flags(_made(), 0.0, (), settings) == ()
    cases = {
        "text_unsure": {"agreement": settings.agreement - 0.01},
        "no_speech": {"voiced": settings.no_speech_voiced - 0.01},
        "tight_edge": {"edge_db": settings.edge_db + 1},
        "clipped": {"clipping": settings.clipping * 2},
        "short": {"seconds": settings.min_seconds - 0.01},
        "language": {"lang_prob": settings.language_prob - 0.01},
    }
    for flag, values in cases.items():
        assert clip_flags(_made(**values), 0.0, (), settings) == (flag,)
    assert clip_flags(_made(), 0.3, ("separation_suspect",), settings) == (
        "overlap",
        "separation_suspect",
    )
    looser = dataclasses.replace(settings, agreement=0.5)
    assert clip_flags(_made(agreement=0.6), 0.0, (), looser) == ()


def test_two_overlapping_clips_with_the_same_words_keep_the_first():
    def clip(ident, start):
        values = {f.name: 0.0 for f in dataclasses.fields(Clip)}
        values.update(id=ident, unit="u", bytes=1, sha256="", text_source="heard", flags=(),
                      emotion={}, start=start, seconds=1.5)  # fmt: skip
        return Clip(**values)

    clips = [clip("b", 2.0), clip("a", 1.0), clip("c", 3.0), clip("d", 8.0)]
    texts = {
        "a": ClipText("", "We ride.", ""),
        "b": ClipText("", "we ride", ""),
        "c": ClipText("", "at dawn", ""),
        "d": ClipText("", "At dawn!", ""),  # the same words said again seconds later
    }
    assert [c.id for c in drop_doubles(clips, texts)] == ["a", "c", "d"]
