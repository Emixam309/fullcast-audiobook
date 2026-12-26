"""Reading subtitle tracks into cues with their speakers; no line leaves build/private/."""

from __future__ import annotations

import json

import pytest

from fullcast.media import guard, subtitles
from fullcast.media.config import MediaItemRef, Selector, SubtitleTrack
from fullcast.media.errors import MediaError
from fullcast.media.subtitles import Cue
from media_builder import add_source, media_project
from subtitle_builder import ass_text, srt_text, vtt_text

SPEAKERS = SubtitleTrack("speakers", Selector(language="en"))
DUB_TEXT = SubtitleTrack("dub_text", Selector(language="en"))
READ = MediaItemRef("serie-s1", "e01")  # vol01, read
HIDDEN = MediaItemRef("serie-s1", "e02")  # unattached: hidden
SECRET = "Quorvane"

FOUR = [
    (1.0, 2.5, "Ilse", "Where were you?"),
    (3.0, 4.25, "Brann (dialect)", "At the mill."),
    (5.0, 6.0, "Ilse / Brann", "Together, then!"),
    (7.0, 8.0, "Garde A", "Halt."),
]


@pytest.fixture
def bounded(tmp_path):
    project = media_project(tmp_path, read_up_to="vol02")
    config = add_source(project, codes=("e01", "e02"), volumes=("vol01", None))
    return project, config


def outside_private(project):
    """Every file of the work outside ``build/private/``, with its bytes."""
    private = project.private_dir.resolve()
    for path in project.root.rglob("*"):
        if path.is_file() and private not in path.resolve().parents:
            yield path, path.read_bytes()


# -- speaker names ----------------------------------------------------------------------------


def test_a_name_is_trimmed_and_its_final_parenthesis_goes_to_the_note():
    assert subtitles.speaker_names("  Brann (dialect) ", ("/", "&")) == (("Brann",), "dialect")
    assert subtitles.speaker_names(" Ilse ", ("/", "&")) == (("Ilse",), "")
    assert subtitles.speaker_names("", ("/", "&")) == ((), "")


def test_separators_split_a_shared_line_and_nothing_else_is_merged():
    assert subtitles.speaker_names("Ilse / Brann", ("/", "&")) == (("Ilse", "Brann"), "")
    assert subtitles.speaker_names("Ilse & Brann & Oda", ("/", "&")) == (
        ("Ilse", "Brann", "Oda"),
        "",
    )
    assert subtitles.speaker_names("Ilse / Brann", ("&",)) == (("Ilse / Brann",), "")
    assert subtitles.speaker_names("Garde A", ("/",)) == (("Garde A",), "")
    assert not subtitles.same_speaker("Garde A", "Garde B")


def test_same_speaker_ignores_case_and_edge_spaces():
    assert subtitles.same_speaker("ilse", "  ILSE ")
    assert not subtitles.same_speaker("Ilse", "Ilsa")


# -- ASS ----------------------------------------------------------------------------------------


def test_an_ass_track_gives_its_cues_with_their_speakers():
    cues = subtitles.parse_ass(ass_text(FOUR), SPEAKERS, 2)
    assert [c.id for c in cues] == [f"speakers-2-{n:05d}" for n in (1, 2, 3, 4)]
    assert [c.speakers for c in cues] == [("Ilse",), ("Brann",), ("Ilse", "Brann"), ("Garde A",)]
    assert cues[1].note == "dialect" and cues[0].note == ""
    assert [(c.start, c.end) for c in cues] == [(1.0, 2.5), (3.0, 4.25), (5.0, 6.0), (7.0, 8.0)]
    assert cues[0].text == "Where were you?" and all(c.role == "speakers" for c in cues)


def test_ass_times_are_read_to_the_hundredth():
    text = ass_text([(0, 1, "Ilse", "x")]).replace("0:00:00.00,0:00:01.00", "1:02:03.45,1:02:04.5")
    (cue,) = subtitles.parse_ass(text, SPEAKERS, 0)
    assert cue.start == pytest.approx(3723.45) and cue.end == pytest.approx(3724.5)


def test_ass_style_and_position_tags_are_removed_and_line_breaks_become_spaces():
    raw = r"{\an8\pos(320,50)}{\i1}Not{\i0} here,\Nnot\nnow."
    (cue,) = subtitles.parse_ass(ass_text([(0, 1, "Ilse", raw)]), SPEAKERS, 0)
    assert cue.text == "Not here, not now."


def test_ass_reads_the_name_field_by_the_format_line_and_skips_comments():
    text = "\n".join([
        "[Events]",
        "Format: Layer, Start, End, Name, Style, Text",
        "Comment: 0,0:00:00.00,0:00:01.00,Oda,Default,ignored",
        "Dialogue: 0,0:00:02.00,0:00:03.00,Oda,Default,Hello, you.",
    ])  # fmt: skip
    (cue,) = subtitles.parse_ass(text, SPEAKERS, 1)
    assert cue.speakers == ("Oda",) and cue.text == "Hello, you." and cue.id == "speakers-1-00001"


def test_ass_cues_are_ranked_by_their_start():
    cues = subtitles.parse_ass(ass_text([(5, 6, "Ilse", "late"), (1, 2, "Brann", "early")]),
                               SPEAKERS, 0)  # fmt: skip
    assert [c.text for c in cues] == ["early", "late"]
    assert [c.id for c in cues] == ["speakers-0-00001", "speakers-0-00002"]


def test_a_track_that_names_nobody_gives_no_speakers():
    (cue,) = subtitles.parse_ass(ass_text([(0, 1, "", "Hm.")]), SPEAKERS, 0)
    assert cue.speakers == () and cue.note == ""


# -- SRT and VTT ------------------------------------------------------------------------------


def test_an_srt_track_names_nobody_and_reads_milliseconds():
    text = srt_text([(1.234, 2.5, "Ilse", "<i>Where</i> were {\\an8}you?"), (3, 4, "", "Here.")])
    cues = subtitles.parse_srt(text, DUB_TEXT, 3)
    assert [c.speakers for c in cues] == [(), ()]
    assert cues[0].start == pytest.approx(1.234) and cues[0].end == pytest.approx(2.5)
    assert cues[0].text == "Where were you?" and cues[0].id == "dub_text-3-00001"


def test_an_srt_text_on_two_lines_is_one_cue():
    text = "1\r\n00:00:01,000 --> 00:00:02,000\r\nWhere were\r\nyou?\r\n\r\n"
    (cue,) = subtitles.parse_srt(text, DUB_TEXT, 0)
    assert cue.text == "Where were you?"


def test_a_vtt_track_reads_its_voice_tag_and_milliseconds():
    text = vtt_text([(1.001, 2.0, "Brann (dialect)", "At the <b>mill</b>."), (3, 4, "", "Hm.")])
    cues = subtitles.parse_vtt(text, SPEAKERS, 0)
    assert cues[0].speakers == ("Brann",) and cues[0].note == "dialect"
    assert cues[0].start == pytest.approx(1.001) and cues[0].text == "At the mill."
    assert cues[1].speakers == ()


def test_a_vtt_track_skips_its_notes_and_takes_short_times():
    text = "WEBVTT\n\nNOTE invented\n\ncue-1\n01:02.500 --> 01:03.000 align:start\n"
    text += "<v.loud Oda>Ho!\n"
    (cue,) = subtitles.parse_vtt(text, SPEAKERS, 0)
    assert (cue.start, cue.end) == (62.5, 63.0) and cue.speakers == ("Oda",)
    assert cue.text == "Ho!"


def test_strip_noise_tags_removes_bracketed_sounds():
    assert subtitles.strip_noise_tags("[door slams] Who is there? [steps]") == "Who is there?"
    assert subtitles.strip_noise_tags("[music]") == ""


# -- files --------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("suffix", "build"), [(".ass", ass_text), (".srt", srt_text), (".vtt", vtt_text)]
)
@pytest.mark.parametrize("encoding", ["utf-8", "utf-8-sig", "utf-16"])
def test_parse_file_reads_by_extension_and_encoding(tmp_path, suffix, build, encoding):
    path = tmp_path / f"speakers-0{suffix}"
    path.write_bytes(build(FOUR).replace("\n", "\r\n").encode(encoding))
    cues = subtitles.parse_file(path, SPEAKERS, 0)
    assert [c.text for c in cues] == [line[3] for line in FOUR]


def test_parse_file_refuses_another_extension(tmp_path):
    path = tmp_path / "speakers-0.sup"
    path.write_bytes(b"\x00")
    with pytest.raises(ValueError, match="^subtitle_format$"):
        subtitles.parse_file(path, SPEAKERS, 0)


def test_a_file_that_is_not_utf8_is_a_unicode_error(tmp_path):
    path = tmp_path / "speakers-0.srt"
    path.write_bytes(srt_text([(0, 1, "", "Caf\u00e9")]).encode("latin-1"))
    with pytest.raises(UnicodeError):
        subtitles.parse_file(path, SPEAKERS, 0)


@pytest.mark.parametrize(
    ("parse", "text", "where"),
    [
        (subtitles.parse_ass, ass_text(FOUR).replace("0:00:03.00", "0:0x:03.00"), "line 11: Start"),
        (subtitles.parse_ass, "[Events]\nDialogue: 0,0:00:00.00,0:00:01.00,,,0,0,0,,x\n",
         "line 2: Format"),
        (subtitles.parse_srt, srt_text(FOUR).replace("00:00:03,000", "00:00:o3,000"),
         "line 6: timing"),
        (subtitles.parse_srt, "1\nWhere were you?\n", "line 1: timing"),
        (subtitles.parse_vtt, vtt_text(FOUR).replace("00:00:05.000", "00:0:05.000"),
         "line 9: timing"),
        (subtitles.parse_vtt, "Where were you?\n", "line 1: WEBVTT"),
    ],
)  # fmt: skip
def test_a_malformed_file_says_where_never_what(parse, text, where):
    with pytest.raises(ValueError) as caught:
        parse(text, SPEAKERS, 0)
    assert str(caught.value) == where


BAD_HOUR = {  # suffix: (codec, builder, the second start written, the line it is on)
    ".ass": ("ass", ass_text, "0:00:03.00", "line 11: Start"),
    ".srt": ("subrip", srt_text, "00:00:03,000", "line 6: timing"),
    ".vtt": ("webvtt", vtt_text, "00:00:03.000", "line 6: timing"),
}


@pytest.mark.parametrize("suffix", sorted(BAD_HOUR))
def test_an_unreadable_hour_of_a_hidden_media_item_shows_nothing_of_the_work(
    bounded, capsys, suffix
):
    project, config = bounded
    codec, build, hour, where = BAD_HOUR[suffix]
    lines = [(1, 2, "Brann", "Now."), (3, 4, f"Ilse / {SECRET}", f"Run, {SECRET}!")]
    text = build(lines, style=f"{SECRET}Style") if suffix == ".ass" else build(lines)
    text = text.replace(hour, f"{SECRET}:{hour}")
    assert text.count(SECRET) >= (2 if suffix == ".srt" else 3)  # SRT names nobody
    path = subtitles.subtitle_path(project, HIDDEN, "speakers", 2, codec)
    path.parent.mkdir(parents=True)
    path.write_text(text, encoding="utf-8")
    with pytest.raises(ValueError) as raw:
        subtitles.parse_file(path, SPEAKERS, 2)
    assert str(raw.value) == where
    with pytest.raises(MediaError) as caught:
        with guard.guarded(project, config, HIDDEN, "subtitle_unreadable"):
            subtitles.parse_file(path, SPEAKERS, 2)
    error = caught.value
    print(error.render())
    assert error.code == "subtitle_unreadable" and error.volume is None
    shown = capsys.readouterr()
    for text_out in (str(error), error.render(), shown.out, shown.err):
        assert SECRET not in text_out and "Run" not in text_out
    log = (path.parent.parent / guard.ERRORS_LOG).read_text(encoding="utf-8")
    assert where in log and SECRET not in log and "Run" not in log
    for place, data in outside_private(project):
        assert SECRET.encode() not in data, place


# -- fix round 1: real files ----------------------------------------------------------------


ASS_HEAD = (
    "[Script Info]\r\nScriptType: v4.00+\r\n\r\n[Events]\r\n"
    "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\r\n"
)


def one_ass(text, name="Ilse"):
    line = f"Dialogue: 0,0:00:01.00,0:00:02.00,Sign,{name},0,0,0,,{text}\r\n"
    return subtitles.parse_ass(ASS_HEAD + line, SPEAKERS, 0)


def test_an_ass_drawing_alone_is_no_cue():
    assert one_ass(r"{\an7\pos(0,0)\p1}m 0 0 l 100 0 100 100 0 100{\p0}") == []


def test_an_ass_drawing_then_text_keeps_only_the_text():
    (cue,) = one_ass(r"{\p1}m 0 0 l 100 0 100 100{\p0}Open the gate")
    assert cue.text == "Open the gate"


def test_an_ass_drawing_without_its_end_runs_to_the_end_of_the_line():
    (cue,) = one_ass(r"Mill{\p2}m 0 0 l 10 0 10 10 0 10")
    assert cue.text == "Mill"
    assert one_ass(r"{\p1}m 0 0 l 10 0 10 10") == []


@pytest.mark.parametrize(
    "text",
    [r"{\pos(320,50)}MILL ROAD", r"{\move(0,0,100,100)}MILL ROAD", r"{\k20}La {\k30}la",
     r"{\K20}La", r"{\kf40}La", r"{\ko15}La", r"{\an8\pos(1,2)}MILL ROAD"],
)  # fmt: skip
def test_a_placed_or_karaoke_ass_line_is_marked_and_kept(text):
    (cue,) = one_ass(text)
    assert cue.overlay is True and cue.text


@pytest.mark.parametrize("text", [r"{\an8}Where were you?", r"{\i1}Where{\i0}", "Where",
                                  r"{\pbo10}Where"])  # fmt: skip
def test_an_ass_line_without_layout_is_no_overlay(text):
    (cue,) = one_ass(text)
    assert cue.overlay is False


def test_srt_and_vtt_cues_are_never_overlays():
    assert not subtitles.parse_srt(srt_text(FOUR), DUB_TEXT, 0)[0].overlay
    assert not subtitles.parse_vtt(vtt_text(FOUR), SPEAKERS, 0)[0].overlay


def test_a_blank_line_inside_an_srt_cue_keeps_the_track():
    text = (
        "1\r\n00:00:01,000 --> 00:00:02,000\r\nWhere were\r\n\r\nyou?\r\n\r\n"
        "2\r\n00:00:03,000 --> 00:00:04,000\r\nAt the mill.\r\n"
    )
    cues = subtitles.parse_srt(text, DUB_TEXT, 0)
    assert [c.text for c in cues] == ["Where were you?", "At the mill."]


def test_a_blank_line_inside_a_vtt_cue_keeps_the_track():
    text = (
        "WEBVTT\n\n00:00:01.000 --> 00:00:02.000\n<v Ilse>Where were\n\nyou?\n\n"
        "00:00:03.000 --> 00:00:04.000\n<v Brann>At the mill.\n"
    )
    cues = subtitles.parse_vtt(text, SPEAKERS, 0)
    assert [(c.speakers, c.text) for c in cues] == [
        (("Ilse",), "Where were you?"),
        (("Brann",), "At the mill."),
    ]


def test_a_block_without_timing_before_any_cue_is_refused():
    with pytest.raises(ValueError, match="^line 3: timing$"):
        subtitles.parse_vtt("WEBVTT\n\nWhere were you?\n", SPEAKERS, 0)


@pytest.mark.parametrize(
    ("parse", "text"),
    [
        (subtitles.parse_srt,
         "1\n00:00:02,000 --> 00:00:01,000\nBackwards.\n\n2\n00:00:03,000 --> 00:00:03,000\n"
         "Nothing.\n\n3\n00:00:05,000 --> 00:00:06,000\nKept.\n"),
        (subtitles.parse_vtt,
         "WEBVTT\n\n00:02.000 --> 00:01.000\nBackwards.\n\n00:03.000 --> 00:03.000\n"
         "Nothing.\n\n00:05.000 --> 00:06.000\nKept.\n"),
        (subtitles.parse_ass,
         ASS_HEAD + "Dialogue: 0,0:00:02.00,0:00:01.00,S,,0,0,0,,Backwards.\n"
         "Dialogue: 0,0:00:03.00,0:00:03.00,S,,0,0,0,,Nothing.\n"
         "Dialogue: 0,0:00:05.00,0:00:06.00,S,,0,0,0,,Kept.\n"),
    ],
)  # fmt: skip
def test_a_line_that_ends_before_it_starts_is_skipped(parse, text):
    cues = parse(text, SPEAKERS, 0)
    assert [(c.id, c.text) for c in cues] == [("speakers-0-00001", "Kept.")]


@pytest.mark.parametrize("note", ["NOTE\tinvented", "NOTE", "STYLE\n::cue { color: red }",
                                  "REGION\nid:one"])  # fmt: skip
def test_vtt_note_style_and_region_blocks_are_skipped(note):
    text = f"WEBVTT\n\n{note}\n\n00:01.000 --> 00:02.000\nHo!\n"
    (cue,) = subtitles.parse_vtt(text, SPEAKERS, 0)
    assert cue.text == "Ho!"


def test_the_parenthesis_of_each_shared_name_goes_to_the_note():
    names, note = subtitles.speaker_names("Ilse (off) / Brann", ("/", "&"))
    assert names == ("Ilse", "Brann") and note == "off"
    names, note = subtitles.speaker_names(" Ilse (off) & Brann (dialect) ", ("/", "&"))
    assert names == ("Ilse", "Brann") and note == "off; dialect"


# -- cues.json and the place of a track ------------------------------------------------------


def test_cues_written_are_read_back_under_build_private(bounded):
    project, _ = bounded
    cues = subtitles.parse_ass(ass_text(FOUR, style=f"{SECRET}Style"), SPEAKERS, 2)
    cues.append(Cue("dub_text-3-00001", "dub_text", 0.5, 1.0, (SECRET,), f"{SECRET}!", "aside"))
    subtitles.write_cues(project, READ, cues)
    assert subtitles.read_cues(project, READ) == cues
    path = project.private_dir / "media" / "sources" / "serie-s1" / "e01" / "cues.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["format"] == 1 and len(data["cues"]) == 5
    assert all(row["overlay"] is False for row in data["cues"])
    for where, body in outside_private(project):
        assert SECRET.encode() not in body, where


def test_overlay_is_written_and_a_file_without_it_reads_false(bounded):
    project, _ = bounded
    cue = Cue("speakers-0-00001", "speakers", 1.0, 2.0, (), "MILL ROAD", "", True)
    subtitles.write_cues(project, READ, [cue])
    assert subtitles.read_cues(project, READ) == [cue]
    path = subtitles.cues_path(project, READ)
    data = json.loads(path.read_text(encoding="utf-8"))
    del data["cues"][0]["overlay"]
    path.write_text(json.dumps(data), encoding="utf-8")
    (old,) = subtitles.read_cues(project, READ)
    assert old.overlay is False and old.text == "MILL ROAD"


def test_read_cues_is_empty_when_the_file_is_missing(bounded):
    project, _ = bounded
    assert subtitles.read_cues(project, HIDDEN) == []


@pytest.mark.parametrize(
    ("codec", "name"),
    [("ass", "speakers-2.ass"), ("ssa", "speakers-2.ass"), ("subrip", "speakers-2.srt"),
     ("webvtt", "speakers-2.vtt")],
)  # fmt: skip
def test_subtitle_path_is_in_the_private_folder_of_the_media_item(bounded, codec, name):
    project, _ = bounded
    path = subtitles.subtitle_path(project, HIDDEN, "speakers", 2, codec)
    folder = project.private_dir / "media" / "sources" / "serie-s1" / "e02" / "subtitles"
    assert path == folder / name


def test_subtitle_path_refuses_an_image_codec(bounded):
    project, _ = bounded
    with pytest.raises(ValueError, match="^subtitle_format$"):
        subtitles.subtitle_path(project, HIDDEN, "speakers", 2, "hdmv_pgs_subtitle")
