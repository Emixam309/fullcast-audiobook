"""fullcast cast approve: the date and the content approved; a change cancels the approval."""

import json

import pytest

from cast_builder import seg, setup_cast, write_annotation
from fullcast import cli
from fullcast.casting.approval import approve_voice, record_audition
from fullcast.casting.cast import Cast
from fullcast.casting.errors import CastingError
from fullcast.casting.needs import missing_needs

CHARACTERS = {"characters": [{"name": "Ilse", "main": True, "voices": "Ilse"}]}
VOICES = {
    "narrator": {"refs": {"calm": "voices/narrator/calm.wav"}, "approved": True},
    "Ilse": {"refs": {"calm": "voices/ilse/calm.wav", "anger": "voices/ilse/anger.wav"}},
}


@pytest.fixture
def cast(project):
    setup_cast(project, VOICES, characters=CHARACTERS)
    write_annotation(project, "vol01", "01", seg("0001", voice="Ilse"))
    return project


def data(project):
    return json.loads((project.root / "cast.json").read_text(encoding="utf-8"))


def approval_needs(project, volume="vol01"):
    loaded = Cast.load(project, volume)
    from fullcast.casting.commands import volume_annotations

    return [n for n in missing_needs(volume_annotations(project, volume), loaded)
            if n.kind == "approval"]  # fmt: skip


def test_approve_records_the_date_and_the_content(cast):
    assert approval_needs(cast)
    approve_voice(cast, "Ilse", today="2026-12-18")
    entry = data(cast)["voices"]["Ilse"]
    assert entry["approved"] is True
    assert entry["approval"]["date"] == "2026-12-18"
    assert set(entry["approval"]["refs"]) == {"calm", "anger"}
    assert approval_needs(cast) == []


def test_changing_a_reference_cancels_the_approval(cast):
    approve_voice(cast, "Ilse", today="2026-12-18")
    (cast.root / "voices" / "ilse" / "calm.wav").write_bytes(b"RIFF other audio")
    (need,) = approval_needs(cast)
    assert "calm" in need.hint and "2026-12-18" in need.hint
    assert Cast.load(cast, "vol01").voices["Ilse"].approved is False


def test_changing_a_transcript_cancels_the_approval(cast):
    approve_voice(cast, "Ilse", today="2026-12-18")
    (cast.root / "voices" / "ilse" / "anger.txt").write_text("Other words.", encoding="utf-8")
    (need,) = approval_needs(cast)
    assert "anger" in need.hint


def test_a_new_reference_after_the_approval_cancels_it(cast):
    approve_voice(cast, "Ilse", today="2026-12-18")
    entry = data(cast)
    entry["voices"]["Ilse"]["refs"]["joy"] = "voices/ilse/joy.wav"
    (cast.root / "cast.json").write_text(json.dumps(entry), encoding="utf-8")
    (cast.root / "voices" / "ilse" / "joy.wav").write_bytes(b"RIFF joy")
    (need,) = approval_needs(cast)
    assert "joy" in need.hint


def test_an_approval_by_hand_without_record_still_holds(cast):
    entry = data(cast)
    entry["voices"]["Ilse"]["approved"] = True
    (cast.root / "cast.json").write_text(json.dumps(entry), encoding="utf-8")
    assert approval_needs(cast) == []


def test_approve_says_what_was_not_listened_to(cast):
    content = approve_voice(cast, "Ilse", today="2026-12-18")
    assert sorted(content.unheard) == [("anger", "no audition"), ("calm", "no audition")]
    loaded = Cast.load(cast, "vol01")
    record_audition(cast, "vol01", "Ilse", "calm", loaded, today="2026-12-18")
    again = approve_voice(cast, "Ilse", today="2026-12-18")
    assert again.unheard == [("anger", "no audition")]
    (cast.root / "voices" / "ilse" / "calm.wav").write_bytes(b"RIFF changed")
    third = approve_voice(cast, "Ilse", today="2026-12-18")
    assert ("calm", "changed since the audition") in third.unheard


def test_a_volume_approval_goes_in_the_block_that_changed_the_recordings(cast):
    entry = data(cast)
    entry["volumes"] = {"vol01": {"Ilse": {"refs": {"calm": "voices/ilse/calm2.wav"}}}}
    (cast.root / "cast.json").write_text(json.dumps(entry), encoding="utf-8")
    (cast.root / "voices" / "ilse" / "calm2.wav").write_bytes(b"RIFF calm 2")
    (cast.root / "voices" / "ilse" / "calm2.txt").write_text("Two.", encoding="utf-8")
    shared = approve_voice(cast, "Ilse", today="2026-12-18")
    assert shared.blocks_to_approve == ["vol01"]
    assert approval_needs(cast)  # still unapproved in vol01
    approve_voice(cast, "Ilse", volume="vol01", today="2026-12-18")
    block = data(cast)["volumes"]["vol01"]["Ilse"]
    assert block["approved"] is True and "calm" in block["approval"]["refs"]
    assert approval_needs(cast) == []


def test_an_unknown_voice_is_refused(cast):
    with pytest.raises(CastingError):
        approve_voice(cast, "Nobody")


def test_an_approval_record_without_approved_is_refused(cast):
    entry = data(cast)
    entry["voices"]["Ilse"]["approval"] = {"date": "2026-12-18", "refs": {}}
    (cast.root / "cast.json").write_text(json.dumps(entry), encoding="utf-8")
    with pytest.raises(CastingError):
        Cast.load(cast, "vol01")


def test_the_cli_approves_and_lists_what_was_not_heard(cast, capsys):
    code = cli.main(["cast", "approve", "Ilse", "--project", str(cast.root)])
    out = capsys.readouterr().out
    assert code == 0
    assert "approved" in out and "not listened to" in out and "anger" in out


@pytest.mark.parametrize("odd", [[1], 3, "x", None, {"calm": 3}, {"calm": [1]}])
def test_an_odd_record_of_auditions_reads_as_nothing_heard(cast, odd):
    path = cast.root / "build" / "private" / "auditions.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"voices": {"Ilse": odd}}), encoding="utf-8")
    done = approve_voice(cast, "Ilse", today="2026-12-18")
    assert done.unheard == [("anger", "no audition"), ("calm", "no audition")]
    record_audition(cast, "vol01", "Ilse", "calm", Cast.load(cast, "vol01"))
    assert approve_voice(cast, "Ilse").unheard == [("anger", "no audition")]


def test_the_blocks_still_to_approve_name_only_the_volumes_read(cast, capsys):
    """Lot 4, D/I-3 (spoiler): a volume past ``read_up_to`` whose block changes the voice is
    counted, never named, by ``fullcast cast approve`` and the page alike (one function)."""
    from fullcast.casting.approval import blocks_shown

    entry = data(cast)
    entry["volumes"] = {v: {"Ilse": {"refs": {"calm": f"voices/ilse/calm-{v}.wav"}}}
                        for v in ("vol01", "vol03")}  # fmt: skip
    (cast.root / "cast.json").write_text(json.dumps(entry), encoding="utf-8")
    for volume in ("vol01", "vol03"):
        (cast.root / "voices" / "ilse" / f"calm-{volume}.wav").write_bytes(b"RIFF calm")
        (cast.root / "voices" / "ilse" / f"calm-{volume}.txt").write_text("Two.", "utf-8")
    assert cast.read_up_to == "vol02"
    assert blocks_shown(cast, ["vol01", "vol03"]) == (["vol01"], 1)
    assert cli.main(["cast", "approve", "Ilse", "--project", str(cast.root)]) == 0
    out = capsys.readouterr().out
    assert "vol01" in out and "vol03" not in out
    assert "1 more past read_up_to" in out
