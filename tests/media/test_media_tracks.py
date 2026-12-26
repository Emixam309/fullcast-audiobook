"""Choosing the tracks of a media item by language and title, and proposing selectors."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from fullcast.media import tracks
from fullcast.media.config import MediaItem, MediaItemRef, Selector, Source, SubtitleTrack
from fullcast.worker.protocol import MediaProbe, MediaTrack
from media_builder import media_project


def track(index, kind, language="eng", title="", codec=None):
    codec = codec or {"audio": "aac", "subtitle": "ass", "video": "h264"}[kind]
    return MediaTrack(index, kind, codec, language, title, 2 if kind == "audio" else 0, 60.0)


def probe(*items):
    return MediaProbe(60.0, tuple(items))


def source(audio=None, subtitles=()):
    return Source(
        name="serie-s1",
        folder=Path("/media_items"),
        pattern=None,
        access="auto",
        dub="serie-s1",
        language="en",
        story="book",
        separate=True,
        speaker=None,
        audio=audio or Selector(),
        subtitles=subtitles,
        media_items=(),
    )


MEDIA_ITEM = MediaItem("e01", "1:x")
TWO_ENGLISH = probe(
    track(0, "video", ""),
    track(1, "audio", title="Main"),
    track(2, "audio", title="Director commentary"),
    track(3, "subtitle"),
)


def test_two_audio_tracks_of_one_language_are_told_apart_by_title_excludes():
    chosen = tracks.choose(
        source(Selector("eng", title_excludes=("commentary",))), MEDIA_ITEM, TWO_ENGLISH
    )
    assert chosen.audio == 1 and chosen.problems == ()


def test_the_language_is_compared_without_case_and_never_the_rank():
    found = tracks.select(TWO_ENGLISH.tracks, "audio", Selector("ENG", title_includes=("MAIN",)))
    assert [t.index for t in found] == [1]


def test_zero_or_two_tracks_name_the_problem():
    assert tracks.choose(source(Selector("eng")), MEDIA_ITEM, TWO_ENGLISH).problems == (
        "audio_ambiguous",
    )
    none = tracks.choose(source(Selector("fre")), MEDIA_ITEM, TWO_ENGLISH)
    assert none.audio is None and none.problems == ("audio_none",)
    subtitles = (
        SubtitleTrack("speakers", Selector("fre")),
        SubtitleTrack("dub_text", Selector()),
    )
    many = probe(track(1, "audio"), track(2, "subtitle"), track(3, "subtitle"))
    chosen = tracks.choose(source(subtitles=subtitles), MEDIA_ITEM, many)
    assert chosen.subtitles == (None, None)
    assert chosen.problems == ("subtitle_none", "subtitle_ambiguous")


def test_a_picture_subtitle_is_not_read():
    for codec in ("hdmv_pgs_subtitle", "dvd_subtitle"):
        found = probe(track(1, "audio"), track(2, "subtitle", codec=codec))
        chosen = tracks.choose(
            source(subtitles=(SubtitleTrack("speakers", Selector()),)), MEDIA_ITEM, found
        )
        assert chosen.subtitles == (None,) and chosen.problems == ("subtitle_is_image",)


def test_the_streams_of_the_media_item_come_before_the_selectors():
    fixed = MediaItem("e01", "1:x", audio_stream=2, subtitle_streams=(3,))
    subtitles = (SubtitleTrack("speakers", Selector("fre")),)
    chosen = tracks.choose(source(Selector("eng"), subtitles), fixed, TWO_ENGLISH)
    assert chosen == tracks.Chosen(2, (3,), ())
    wrong = MediaItem("e01", "1:x", audio_stream=3)
    assert tracks.choose(source(), wrong, TWO_ENGLISH).problems == ("audio_none",)


def test_propose_gives_selectors_when_one_reading_fits_every_file():
    first = probe(track(0, "video", ""), track(1, "audio", "fre"), track(2, "subtitle", "fre"))
    second = probe(track(0, "video", ""), track(3, "audio", "fre"), track(1, "subtitle", "fre"))
    audio, subtitles = tracks.propose([first, second])
    assert audio == Selector()
    assert subtitles == (SubtitleTrack("speakers", Selector()),)


def test_propose_gives_none_when_the_files_do_not_agree():
    dual = probe(track(1, "audio", "jpn"), track(2, "audio", "fre"))
    one = probe(track(1, "audio", "fre"))
    # two readings of the dual file (either language) fit it: no choice made for the owner
    assert tracks.propose([dual]) is None
    assert tracks.propose([one, probe(track(1, "video", ""))]) is None
    assert tracks.propose([]) is None


def test_propose_picks_the_language_that_fits_every_file():
    dual = probe(track(1, "audio", "jpn"), track(2, "audio", "fre"))
    french = probe(track(1, "audio", "fre"))
    audio, subtitles = tracks.propose([dual, french])
    assert audio == Selector("fre") and subtitles == ()


def test_probe_json_round_trips_with_no_title_of_the_media_item(tmp_path):
    project = media_project(tmp_path)
    ref = MediaItemRef("serie-s1", "e01")
    assert tracks.read_probe(project, ref) is None
    tracks.write_probe(project, ref, TWO_ENGLISH)
    path = project.build_dir / "media" / "sources" / "serie-s1" / "e01" / "probe.json"
    assert path.is_file()
    assert sorted(json.loads(path.read_text("utf-8"))) == [
        "format",
        "seconds",
        "tracks",
    ]
    assert tracks.read_probe(project, ref) == TWO_ENGLISH


# -- fix round 1: language forms, a tie broken by the dub's language, titles kept private ------


@pytest.mark.parametrize(
    ("track_language", "wanted", "same"),
    [
        ("eng", "en", True),
        ("ENG", "en", True),
        ("fre", "fr", True),
        ("fra", "fr", True),
        ("fre", "fra", True),
        ("ger", "deu", True),
        ("deu", "de", True),
        ("pt-BR", "pt", True),
        ("por", "pt-br", False),
        ("eng", "fr", False),
        ("XYZ", "xyz", True),
        ("xyz", "xy", False),
        ("", "en", False),
    ],
)
def test_two_and_three_letter_forms_of_a_language_are_the_same(track_language, wanted, same):
    assert tracks.same_language(track_language, wanted) is same


def test_a_selector_written_on_two_letters_keeps_the_tracks_of_three():
    found = tracks.select(TWO_ENGLISH.tracks, "audio", Selector("en", title_excludes=("director",)))
    assert [t.index for t in found] == [1]
    french = probe(track(1, "audio", "fra"), track(2, "audio", "jpn"))
    assert tracks.choose(source(Selector("fr")), MEDIA_ITEM, french).audio == 1


ORIGIN_AND_DUB = probe(track(1, "audio", "jpn"), track(2, "audio", "fre"))


def test_propose_breaks_a_tie_by_the_language_of_the_dub():
    assert tracks.propose([ORIGIN_AND_DUB]) is None  # unchanged without the language
    audio, _ = tracks.propose([ORIGIN_AND_DUB, ORIGIN_AND_DUB], language="fr")
    assert audio == Selector("fre")


def test_propose_still_gives_nothing_for_two_tracks_in_the_language_of_the_dub():
    described = probe(
        track(1, "audio", "fre", "Main"), track(2, "audio", "fre", "Audio description")
    )
    with_origin = probe(
        track(0, "audio", "jpn"),
        track(1, "audio", "fre", "Main"),
        track(2, "audio", "fre", "Audio description"),
    )
    assert tracks.propose([described], language="fr") is None
    # the one reading left (the origin) is not the dub
    assert tracks.propose([with_origin], language="fr") is None


def test_propose_with_a_language_keeps_an_untagged_single_track():
    audio, _ = tracks.propose([probe(track(1, "audio", ""))], language="fr")
    assert audio == Selector()


def test_propose_never_writes_a_title_nor_a_language_label():
    labelled = probe(track(1, "audio", "Main dub"), track(2, "audio", "jpn", "Original"))
    audio, _ = tracks.propose([labelled])
    assert audio == Selector("jpn")  # by its code; never by the label or a title


def test_probe_json_holds_no_title_and_no_language_label(tmp_path):
    project = media_project(tmp_path)
    ref = MediaItemRef("serie-s1", "e01")
    labelled = probe(
        track(1, "audio", "fre", "Commentary of the Secret Night"),
        track(2, "subtitle", "Secret Night signs"),
    )
    tracks.write_probe(project, ref, labelled)
    path = project.build_dir / "media" / "sources" / "serie-s1" / "e01" / "probe.json"
    text = path.read_text(encoding="utf-8")
    assert "Secret Night" not in text
    rows = json.loads(text)["tracks"]
    assert [(r["language"], r["title"]) for r in rows] == [("fre", ""), ("und", "")]
    private = project.private_dir / "media" / "sources" / "serie-s1" / "e01"
    assert json.loads((private / "track_titles.json").read_text("utf-8")) == {
        "1": "Commentary of the Secret Night"
    }
    assert tracks.read_probe(project, ref) == labelled  # titles put back: selectors still work
    (private / "track_titles.json").unlink()
    assert tracks.read_probe(project, ref) is None  # read again rather than without titles


# -- fix round 2: private files required, no fall back on another language, tight codes ------


def test_read_probe_gives_none_when_a_private_file_is_missing(tmp_path):
    project = media_project(tmp_path)
    ref = MediaItemRef("serie-s1", "e01")
    bare = probe(
        track(1, "audio", "fre")
    )  # no title, no label: the private files are still written
    tracks.write_probe(project, ref, bare)
    private = project.private_dir / "media" / "sources" / "serie-s1" / "e01"
    assert json.loads((private / "track_titles.json").read_text("utf-8")) == {}
    assert json.loads((private / "track_languages.json").read_text("utf-8")) == {}
    assert tracks.read_probe(project, ref) == bare
    for name in ("track_titles.json", "track_languages.json"):
        tracks.write_probe(project, ref, TWO_ENGLISH)
        (private / name).unlink()
        assert tracks.read_probe(project, ref) is None
        tracks.write_probe(project, ref, TWO_ENGLISH)
        (private / name).write_text("not json", encoding="utf-8")
        assert tracks.read_probe(project, ref) is None


def test_propose_with_a_language_never_falls_back_on_another_language():
    origin_and_untagged = probe(
        track(1, "audio", "jpn"), track(2, "audio", "und", "Main"), track(3, "audio", "und", "AD")
    )
    assert tracks.propose([origin_and_untagged], language="fr") is None
    audio, _ = tracks.propose([origin_and_untagged])  # without the language: unchanged
    assert audio == Selector("jpn")
    audio, _ = tracks.propose([ORIGIN_AND_DUB], language="fr")
    assert audio == Selector("fre")


@pytest.mark.parametrize("text", ["en", "eng", "FRE", "pt-BR", "zh-Hans", "es-419", "und"])
def test_a_language_code(text):
    assert tracks.is_language_code(text)


@pytest.mark.parametrize(
    "text", ["fr-hidden-duel", "Hidden Duel", "fr-ca-x", "abcd", "e", "fr-c", "fr-12", "en-US-x"]
)
def test_not_a_language_code(text):
    assert not tracks.is_language_code(text)
