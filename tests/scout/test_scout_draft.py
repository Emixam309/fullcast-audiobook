"""``fullcast scout draft``: the tool's draft of a voice's ordinary tone, written in its proposal,
then checked by ``fullcast scout table`` and made by ``fullcast cast add-many``."""

from __future__ import annotations

import json
import math
from types import SimpleNamespace

from fake_cast_session import spoken
from fake_media_session import install
from fullcast import cli
from fullcast.languages import get_language
from fullcast.media.config import MediaItemRef, ReferenceSettings
from fullcast.scout.clips import ClipText
from fullcast.scout.draft import draft_parts, fits_draft
from fullcast.scout.proposals import load_proposal
from fullcast.scout.rows import RowClip
from fullcast.scout.speakers import load_table
from scout_builder import SOURCE, prepared, scout_project, write_cast, write_cues

ENGLISH = get_language("en")
SENTENCES = ("We ride at dawn today.", "The river runs high now.", "Keep the fire low tonight.")


def run(project, capsys, *words):
    code = cli.main([*words, "--project", str(project.root)])
    out = capsys.readouterr()
    return code, out.out + out.err


def ready(tmp_path, monkeypatch, capsys, media_items: dict[str, tuple[str, ...]]):
    """Ilse says ``media_items[code]`` in each media item; every line cut and measured."""
    project = scout_project(tmp_path)
    write_cast(project, ["Ilse"])
    for code, sentences in media_items.items():
        sound = spoken(*sentences, lead=1.0, pause=2.0)
        cues = [(a - 0.1, b + 0.1, "Ilse", s) for (a, b), s in zip(sound["loud"], sentences,
                                                                  strict=True)]  # fmt: skip
        write_cues(project, code, cues)
        prepared(project, code, sound["words"], seconds=sound["seconds"])
    assert run(project, capsys, "scout", "speakers", SOURCE)[0] == 0
    install(monkeypatch)
    assert run(project, capsys, "scout", "clips", SOURCE, "--all")[0] == 0
    ilse = load_table(project).find(SOURCE, "Ilse")[0]
    assert run(project, capsys, "scout", "speakers", SOURCE, "--set", ilse.id, "voice=Ilse")[0] == 0
    return project


def found(ident, seconds, *, level="mid", flags=(), start=0.0, code="e01", distance=0.1):
    clip = SimpleNamespace(id=ident, seconds=seconds, start=start)
    return RowClip(clip, MediaItemRef(SOURCE, code), distance, 0.1, 0.0, level, flags)


def parts_of(clips, target):
    texts = {c.clip.id: ClipText("A whole line.", "", "") for c in clips}
    parts = draft_parts(clips, texts, ENGLISH, target=target, gap=0.35, timbre_only=False)
    return [p.clip for p in parts]


def test_the_closest_to_the_centre_are_taken_and_listed_in_story_order():
    clips = [found("a", 3.0, distance=0.9), found("b", 3.0, distance=0.1),
             found("c", 3.0, distance=0.3), found("d", 3.0, distance=0.2)]  # fmt: skip
    assert parts_of(clips, (8.0, 12.0)) == ["b", "c", "d"]  # "a", far, is left out
    assert parts_of(clips[:3], (8.0, 20.0)) == ["a", "b", "c"]  # "a" only for lack of matter
    assert parts_of(clips, (8.0, 12.0)) == parts_of(clips, (8.0, 12.0))


def test_without_a_distance_the_story_order_decides():
    nan = math.nan
    clips = [found(name, 3.0, distance=nan) for name in "abcd"]
    assert parts_of(clips, (8.0, 12.0)) == ["a", "b", "c"]


def test_the_script_filters_length_and_words():
    settings = ReferenceSettings()
    line = "We ride at dawn."
    assert fits_draft(found("a", 3.0), line, settings, timbre_only=False)
    assert not fits_draft(found("a", 0.9), line, settings, timbre_only=False)
    assert not fits_draft(found("a", 6.5), line, settings, timbre_only=False)
    assert not fits_draft(found("a", 3.0), "Oh, a.", settings, timbre_only=False)
    assert fits_draft(found("a", 3.0), "Oh, a.", settings, timbre_only=True)


def test_the_parts_are_clean_low_or_mid_in_order_within_the_target():
    clips = [
        found("a", 3.0), found("loud", 3.0, level="high"), found("b", 3.0, flags=("overlap",)),
        found("c", 2.0, level="low"), found("long", 9.0), found("d", 3.0), found("e", 3.0),
    ]  # fmt: skip
    texts = {c.clip.id: ClipText("A whole line.", "", "") for c in clips}
    parts = draft_parts(clips, texts, ENGLISH, target=(8.0, 12.0), gap=0.35, timbre_only=False)
    # a + c + d = 8.7 s with two gaps; "long" would pass 12 s and is skipped
    assert [p.clip for p in parts] == ["a", "c", "d"]
    assert parts[0].window == (0.0, 3.0)


def test_the_last_part_ends_a_sentence_and_nothing_to_draft_is_empty():
    clips = [found("a", 3.0), found("b", 3.0), found("c", 3.0)]
    texts = {"a": ClipText("We go.", "", ""), "b": ClipText("and then", "", ""),
             "c": ClipText("so we", "", "")}  # fmt: skip
    parts = draft_parts(clips, texts, ENGLISH, target=(8.0, 20.0), gap=0.35, timbre_only=False)
    assert [p.clip for p in parts] == ["a"]
    none = draft_parts([found("x", 3.0, level="high")], {}, ENGLISH, target=(8.0, 20.0), gap=0.35,
                       timbre_only=False)  # fmt: skip
    assert none == ()


def test_a_draft_passes_scout_table_and_cast_add_many(tmp_path, monkeypatch, capsys):
    project = ready(tmp_path, monkeypatch, capsys, {"e01": SENTENCES})
    code, out = run(project, capsys, "scout", "draft", "Ilse")
    assert code == 0, out
    path = project.root / "media" / "proposals" / "ilse.json"
    assert out.strip().splitlines()[-1] == f"next: fullcast scout table {path}"
    proposal = load_proposal(path)
    parts = proposal.refs["calm"].parts
    assert len(parts) == 3 and proposal.volume is None and not proposal.timbre_only
    assert [p.window[0] for p in parts] == sorted(p.window[0] for p in parts)
    code, out = run(project, capsys, "scout", "table", str(path))
    assert code == 0, out
    table = out.strip().splitlines()[-1].removeprefix("next: fullcast cast add-many ").strip()
    code, out = run(project, capsys, "cast", "add-many", table)
    assert code == 0, out
    cast = json.loads((project.root / "cast.json").read_text(encoding="utf-8"))
    assert "calm" in cast["voices"]["Ilse"]["refs"]


def test_a_voice_of_a_read_volume_not_yet_in_the_cast_goes_through(tmp_path, monkeypatch, capsys):
    """Ilse is named by the annotations of vol01 (read) but cast.json does not hold her yet: the
    draft is not hidden, and the command scout table prints works as it is."""
    from cast_builder import seg, write_annotation

    project = ready(tmp_path, monkeypatch, capsys, {"e01": SENTENCES})
    cast_path = project.root / "cast.json"
    cast = json.loads(cast_path.read_text(encoding="utf-8"))
    del cast["voices"]["Ilse"]
    cast_path.write_text(json.dumps(cast), encoding="utf-8")
    write_annotation(project, "vol02", "01", seg("0001", voice="Ilse"))  # she recurs, unread
    code, out = run(project, capsys, "scout", "draft", "Ilse")
    assert code == 0, out
    path = project.root / "media" / "proposals" / "ilse.json"
    assert path.is_file() and not list((project.root / "media-store").rglob("prop-*.json"))
    code, out = run(project, capsys, "scout", "table", str(path))
    assert code == 0, out
    command = out.strip().splitlines()[-1].removeprefix("next: ").split()
    assert command[:3] == ["fullcast", "cast", "add-many"] and "--volume" not in command
    code, out = run(project, capsys, *command[1:])
    assert code == 0, out
    cast = json.loads(cast_path.read_text(encoding="utf-8"))
    assert "calm" in cast["voices"]["Ilse"]["refs"]


def test_a_key_already_proposed_is_kept_unless_replace(tmp_path, monkeypatch, capsys):
    project = ready(tmp_path, monkeypatch, capsys, {"e01": SENTENCES})
    assert run(project, capsys, "scout", "draft", "Ilse")[0] == 0
    path = project.root / "media" / "proposals" / "ilse.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    data["refs"]["calm"]["parts"] = data["refs"]["calm"]["parts"][:1]
    data["refs"]["calm"]["why"] = "the owner's choice"
    path.write_text(json.dumps(data), encoding="utf-8")
    before = path.read_text(encoding="utf-8")
    code, out = run(project, capsys, "scout", "draft", "Ilse")
    assert code == 0 and "calm: kept" in out
    assert path.read_text(encoding="utf-8") == before
    code, out = run(project, capsys, "scout", "draft", "Ilse", "--replace")
    assert code == 0 and "calm: drafted, 3 part(s)" in out
    assert len(load_proposal(path).refs["calm"].parts) == 3
    again = path.read_text(encoding="utf-8")
    assert run(project, capsys, "scout", "draft", "Ilse", "--replace")[0] == 0
    assert path.read_text(encoding="utf-8") == again  # same input, same proposal


def test_nothing_to_draft_still_creates_the_file(tmp_path, monkeypatch, capsys):
    project = ready(tmp_path, monkeypatch, capsys, {"e01": ("and then we", "so the river")})
    code, out = run(project, capsys, "scout", "draft", "Ilse")
    assert code == 0 and "no key drafted" in out
    assert load_proposal(project.root / "media" / "proposals" / "ilse.json").refs == {}
