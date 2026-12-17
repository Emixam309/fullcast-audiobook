"""Fix round 2 of the casting review: approval per part, exact names, LoRA paths."""

import sys

import pytest

from cast_builder import annotation, seg, setup_cast, write_ref
from fullcast.casting import needs as needs_module
from fullcast.casting.cast import Cast
from fullcast.casting.errors import CastingError
from fullcast.casting.needs import missing_needs

CHARACTERS = {
    "narrator": "Ilse",
    "characters": [{"name": "Ilse", "voices": "Ilse"}, {"name": "Guard", "voices": "Guard"}],
}
ILSE = {"refs": {"calm": "voices/i/calm.wav", "fear": "voices/i/fear.wav"}, "approved": True}
GUARD = {"refs": {"calm": "voices/g/calm.wav"}, "approved": True}


def lora_folder(root, relative):
    folder = root / relative
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "lora_config.json").write_text("{}", encoding="utf-8")


def approval_needs(project, block):
    setup_cast(
        project,
        {"Ilse": ILSE, "Guard": GUARD},
        characters=CHARACTERS,
        volumes={"vol03": {"Ilse": block}},
    )
    lora_folder(project.root, "loras/ilse")
    lora_folder(project.root, "loras/ilse3")
    needs = missing_needs([annotation("vol03", "01", seg())], Cast.load(project, "vol03"))
    return [n for n in needs if n.kind == "approval"]


@pytest.mark.parametrize(
    "block",
    [
        {"refs": {"calm": "voices/i/calm3.wav"}},
        {"lora": "loras/ilse3"},
        {"timbre_only": True},
        {"same_as": "Guard"},
    ],
)
def test_a_block_that_changes_the_recordings_needs_its_own_approval(project, block):
    (need,) = approval_needs(project, block)
    assert need.voice == "Ilse"
    assert "block" in need.hint
    assert approval_needs(project, {**block, "approved": True}) == []


def test_a_block_that_changes_only_fallbacks_keeps_the_shared_approval(project):
    assert approval_needs(project, {"fallbacks": {"anger": "calm"}}) == []


def test_shared_approval_still_holds_in_other_volumes(project):
    approval_needs(project, {"refs": {"calm": "voices/i/calm3.wav"}})
    needs = missing_needs([annotation("vol02", "01", seg())], Cast.load(project, "vol02"))
    assert [n for n in needs if n.kind == "approval"] == []


def test_a_shared_borrower_needs_its_own_approval(project):
    setup_cast(project, {"Guard": GUARD, "Ilse": {"same_as": "Guard"}}, characters=CHARACTERS)
    needs = missing_needs([annotation("vol01", "01", seg())], Cast.load(project, "vol01"))
    assert [(n.kind, n.voice) for n in needs] == [("approval", "Ilse")]


def test_an_exact_name_wins_over_a_case_hint(project, monkeypatch):
    setup_cast(project, {"Ilse": ILSE}, characters=CHARACTERS, refs=False)
    write_ref(project.root, "voices/i/calm.wav")
    folder = project.root / "voices" / "i"
    real = needs_module._Disk._listing

    def listing(self, path):  # a case-sensitive disk holding both calm.wav and Calm.wav
        names = real(self, path)
        return names | {"Calm.wav"} if path == folder else names

    monkeypatch.setattr(needs_module._Disk, "_listing", listing)
    needs = missing_needs([annotation("vol01", "01", seg())], Cast.load(project, "vol01"))
    assert needs == []


def test_absolute_lora_of_another_kind_of_system_is_refused(project):
    foreign = "C:/loras/ilse" if sys.platform != "win32" else "/loras/ilse"
    setup_cast(project, {"Ilse": {**ILSE, "lora": foreign}}, refs=False)
    with pytest.raises(CastingError) as caught:
        Cast.load(project, "vol01")
    assert "absolute" in str(caught.value)


@pytest.mark.parametrize(
    "make, hint",
    [
        (lambda p: None, "does not exist"),
        (lambda p: (p.parent.mkdir(parents=True), p.write_bytes(b"weights")), "single file"),
        (lambda p: p.mkdir(parents=True), "lora_config.json"),
    ],
)
def test_lora_must_be_a_folder_with_its_config(project, make, hint):
    setup_cast(project, {"Ilse": {**ILSE, "lora": "loras/ilse"}}, characters=CHARACTERS)
    make(project.root / "loras" / "ilse")
    needs = missing_needs([annotation("vol01", "01", seg())], Cast.load(project, "vol01"))
    assert [n.kind for n in needs] == ["lora"]
    assert hint in needs[0].hint


# -- round 3: a borrower plays its lender's recordings -----------------------------------

BORROW_CHARACTERS = {
    "characters": [
        {"name": "Ilse", "voices": "Ilse"},
        {"name": "Guard", "main": True, "voices": "Guard"},
    ]
}


def borrower_approvals(project, block, guard_main=True):
    characters = BORROW_CHARACTERS
    if not guard_main:
        characters = {
            "characters": [{"name": "Ilse", "voices": "Ilse"}, {"name": "Guard", "voices": "Guard"}]
        }
    setup_cast(
        project,
        {"Ilse": ILSE, "Guard": {"same_as": "Ilse", "approved": True}},
        characters=characters,
        volumes={"vol03": block},
    )
    needs = missing_needs(
        [annotation("vol03", "01", seg(voice="Guard"))], Cast.load(project, "vol03")
    )
    return [(n.voice, n.hint) for n in needs if n.kind == "approval"]


NEW_ILSE = {"Ilse": {"refs": {"calm": "voices/i/calm3.wav"}, "approved": True}}


def test_borrower_of_recordings_changed_by_the_block_is_unapproved(project):
    (only,) = borrower_approvals(project, NEW_ILSE)
    assert only[0] == "Guard" and "block" in only[1]


def test_borrower_approved_in_the_block_keeps_its_approval(project):
    assert borrower_approvals(project, {**NEW_ILSE, "Guard": {"approved": True}}) == []


def test_borrower_keeps_its_approval_when_the_lender_block_changes_only_fallbacks(project):
    assert borrower_approvals(project, {"Ilse": {"fallbacks": {"anger": "calm"}}}) == []


def test_minor_borrower_raises_no_approval_need(project):
    assert borrower_approvals(project, NEW_ILSE, guard_main=False) == []
