"""The volume audit: words said wrong, from the transcripts stored with the takes."""

import json

import pytest

from fullcast import cli
from fullcast.engine import cache
from fullcast.engine.retakes import Retakes
from fullcast.languages import get_language
from fullcast.quality import audit
from fullcast.quality.audit import audit_take, audit_volume
from fullcast.quality.transcript import Transcript, Word
from fullcast.text.lexicon import Lexicon
from plan_builder import english_work, narr, plan_of, quote, tag
from take_builder import store

EN = get_language("en")


def heard(*words):
    """Words heard, each (text, probability) or text (probability 0.95)."""
    pairs = [w if isinstance(w, tuple) else (w, 0.95) for w in words]
    return Transcript(
        " ".join(w for w, _ in pairs),
        "en",
        tuple(Word(w, 0.3 * i, 0.3 * i + 0.25, p) for i, (w, p) in enumerate(pairs)),
    )


def findings_for(project, segment, *words, lexicon=None):
    take = plan_of(project, segment).takes[0]
    return audit_take(take, heard(*words), EN, lexicon or Lexicon())


def test_a_take_heard_as_written_has_nothing_to_say(tmp_path):
    project = english_work(tmp_path)
    assert findings_for(project, narr("0001", 0, "The orchard was white."),
                        "The", "orchard", "was", "white.") == []  # fmt: skip


def test_one_word_heard_otherwise_and_unsure_weighs_one(tmp_path):
    project = english_work(tmp_path)
    found = findings_for(project, narr("0001", 0, "The orchard was white."),
                         "The", ("archer", 0.4), "was", "white.")  # fmt: skip
    assert [(f.kind, f.expected, f.heard, f.weight) for f in found] == [
        ("replaced", "orchard", "archer", 1)
    ]


def test_a_word_heard_otherwise_with_confidence_is_whispers_spelling(tmp_path):
    # Whisper heard it clearly: its spelling, not a word said wrong (lenient, as asked)
    project = english_work(tmp_path)
    found = findings_for(project, narr("0001", 0, "The orchard was white."),
                         "The", ("archer", 0.9), "was", "white.")  # fmt: skip
    assert [f.weight for f in found] == [0]


def test_two_words_swallowed_at_once_weigh_two(tmp_path):
    project = english_work(tmp_path)
    found = findings_for(project, narr("0001", 0, "The orchard was white with blossom."),
                         "The", "orchard", "blossom.")  # fmt: skip
    assert [(f.kind, f.expected, f.weight) for f in found] == [("swallowed", "was white with", 2)]


def test_short_words_swallowed_are_not_counted(tmp_path):
    # stutters and interjections ("b-but", "oh") are often not written by Whisper
    project = english_work(tmp_path)
    found = findings_for(project, narr("0001", 0, "The orchard, oh, was white."),
                         "The", "orchard", "was", "white.")  # fmt: skip
    assert found == []


def test_a_word_heard_doubtfully_is_a_warning_only(tmp_path):
    project = english_work(tmp_path)
    found = findings_for(project, narr("0001", 0, "The orchard was white."),
                         "The", ("orchard", 0.2), "was", "white.")  # fmt: skip
    assert [(f.kind, f.weight) for f in found] == [("doubtful", 0)]


def test_a_number_heard_as_digits_is_not_a_word_said_wrong(tmp_path):
    project = english_work(tmp_path)
    found = findings_for(project, narr("0001", 0, "She counted forty seven sheep."),
                         "She", "counted", ("47", 0.5), "sheep.")  # fmt: skip
    assert found == []


def test_close_spellings_are_not_words_said_wrong(tmp_path):
    project = english_work(tmp_path)
    found = findings_for(project, narr("0001", 0, "The greyhound slept."),
                         "The", ("grey", 0.3), ("hound", 0.3), "slept.")  # fmt: skip
    assert [f.weight for f in found] == []


LEXICON = "\\bSiobhan\\b\tShivawn\tread letter by letter\n"


def with_lexicon(tmp_path):
    project = english_work(tmp_path)
    (project.root / "lexicon.tsv").write_text(LEXICON, encoding="utf-8")
    return project, Lexicon.load(project)


def test_a_respelled_name_heard_the_books_way_or_the_lexicons_way_is_admitted(tmp_path):
    project, lexicon = with_lexicon(tmp_path)
    segment = narr("0001", 0, "Then Siobhan came down the hill.")
    for name in ("Siobhan", "Shivawn"):
        words = ["Then", (name, 0.5), "came", "down", "the", "hill."]
        assert findings_for(project, segment, *words, lexicon=lexicon) == []


def test_a_respelled_name_heard_without_its_accents_is_admitted(tmp_path):
    # "Eloi" heard for the book's "Éloi" respelt "Éloua" was a retake of a name said right
    project = english_work(tmp_path)
    (project.root / "lexicon.tsv").write_text("\\bÉloi\\b\tÉloua\n", encoding="utf-8")
    lexicon = Lexicon.load(project)
    segment = narr("0001", 0, "The bells rang for Éloi and the lamps were lit.")
    words = ["The", "bells", "rang", "for", ("Eloi", 0.8), "and", "the", "lamps", "were", "lit."]
    assert findings_for(project, segment, *words, lexicon=lexicon) == []


def test_a_name_respelled_twice_heard_close_to_its_middle_form_is_admitted(tmp_path):
    # one rule translates the name, a second respells the translation: heard close to the
    # translation ("Iron Lanse" for "Iron Lance"), it was said right
    project = english_work(tmp_path)
    rules = "\\bThornbolt\\b\tIron Lance\n\\bIron Lance\\b\tAyern Lahns\n"
    (project.root / "lexicon.tsv").write_text(rules, encoding="utf-8")
    lexicon = Lexicon.load(project)
    segment = narr("0001", 0, "She cast Thornbolt at the wall.")
    words = ["She", "cast", ("Iron", 0.3), ("Lanse", 0.3), "at", "the", "wall."]
    assert findings_for(project, segment, *words, lexicon=lexicon) == []


def test_a_respelled_name_heard_as_other_words_weighs_as_any_word(tmp_path):
    # Whisper writes an invented name its own way, with confidence, when it is said right:
    # weighing every respelled name 2 made 86 needless retakes on a real volume
    project, lexicon = with_lexicon(tmp_path)
    segment = narr("0001", 0, "Then Siobhan came down the hill.")
    for probability, weight in ((0.9, 0), (0.5, 1)):
        found = findings_for(project, segment, "Then", ("Seaborn", probability), "came",
                             "down", "the", "hill.", lexicon=lexicon)  # fmt: skip
        assert [(f.expected, f.weight) for f in found] == [("shivawn", weight)]


def test_a_speech_tag_is_judged_on_the_tag_alone(tmp_path):
    project = english_work(tmp_path)
    plan = plan_of(project, quote("0001", 1, '"You are late," '), tag("0002", 1, "said Ilse."))
    take = plan.takes[1]
    assert take.carrier
    assert audit_take(take, heard("said", "Ilse."), EN, Lexicon()) == []
    found = audit_take(take, heard("said"), EN, Lexicon())
    assert [(f.kind, f.expected) for f in found] == [("swallowed", "ilse")]


def test_two_respelled_names_each_heard_another_way_are_admitted(tmp_path):
    # neither whole reading matches: each name is admitted by its own lexicon rule
    project = english_work(tmp_path)
    rules = LEXICON + "\\bBrannagh\\b\tBrannah\n"
    (project.root / "lexicon.tsv").write_text(rules, encoding="utf-8")
    lexicon = Lexicon.load(project)
    segment = narr("0001", 0, "Siobhan met Brannagh at dawn.")
    words = [("Siobhan", 0.5), "met", ("Brannah", 0.5), "at", "dawn."]
    assert findings_for(project, segment, *words, lexicon=lexicon) == []


# -- a volume ----------------------------------------------------------------------------------

SEGMENTS = (
    narr("0001", 0, "The orchard was white with blossom."),
    quote("0002", 1, '"Nobody came up the road this morning."'),
    narr("0003", 2, "The dogs slept by the door."),
)
WORDS = {
    "0001": ["The", "orchard", "blossom."],  # two words swallowed: retaken
    "0002": ["Nobody", ("calm", 0.3), "up", "the", "road", "this", "morning."],  # warning
}


def made_volume(tmp_path, read_up_to=None, skip=()):
    project = english_work(tmp_path, read_up_to=read_up_to)
    plan = plan_of(project, *SEGMENTS)
    for take in plan:
        if take.segment_ids[0] in skip:
            continue
        words = WORDS.get(take.segment_ids[0], take.text.strip('"').split())
        store(project.root, take.key, words=[w if isinstance(w, tuple) else (w, 0.95)
                                             for w in words])  # fmt: skip
    return project, plan


def test_a_volume_gives_the_lines_to_retake_and_the_warnings(tmp_path):
    project, plan = made_volume(tmp_path)
    report = audit_volume(project, "vol01")
    assert [(r.chapter, r.segment_ids, r.line_key) for r in report.retakes] == [
        ("01", ("0001",), plan.takes[0].line_key)
    ]
    assert [(w.segment_ids, w.kind) for w in report.warnings] == [(("0002",), "replaced")]
    assert report.audited == 3 and report.not_made == 0
    assert report.by_voice() == {"narrator": 1, "Ilse": 1}
    assert report.by_word() == {"was white with": 1, "came": 1}


def test_the_audit_never_transcribes_a_take_again(tmp_path, monkeypatch):
    from fullcast import session

    def no_worker(*args, **kwargs):
        raise AssertionError("the audit started a worker")

    monkeypatch.setattr(session.WorkerSession, "__init__", no_worker)
    project, _ = made_volume(tmp_path, skip=("0003",))
    report = audit_volume(project, "vol01")
    assert report.audited == 2 and report.not_made == 1


def test_a_take_with_no_word_times_is_counted_not_judged(tmp_path):
    project, plan = made_volume(tmp_path)
    store(project.root, plan.takes[2].key)  # a record without words
    report = audit_volume(project, "vol01")
    assert report.without_words == 1 and report.audited == 2


def test_the_command_prints_counts_and_writes_the_details(tmp_path, capsys):
    project, plan = made_volume(tmp_path)
    assert cli.main(["audit", "vol01", "--project", str(project.root)]) == 0
    out = capsys.readouterr().out
    assert "3 takes audited" in out and "1 line(s) to retake" in out and "1 warning(s)" in out
    details = json.loads((project.root / "build" / "audit" / "vol01.json").read_text("utf-8"))
    assert details["retakes"][0]["segment_ids"] == ["0001"]
    assert details["by_word"] == {"was white with": 1, "came": 1}
    assert not Retakes.load(project, "vol01").numbers


def test_past_the_boundary_the_screen_shows_counts_only(tmp_path, capsys):
    project, _ = made_volume(tmp_path, read_up_to="vol00")
    assert cli.main(["audit", "vol01", "--project", str(project.root)]) == 0
    out = capsys.readouterr().out
    assert "build/private/" in out and "white" not in out and "narrator" not in out
    assert not (project.root / "build" / "audit").exists()


def test_the_command_can_ask_the_retakes(tmp_path, capsys):
    project, plan = made_volume(tmp_path)
    assert cli.main(["audit", "vol01", "--retake", "--project", str(project.root)]) == 0
    assert Retakes.load(project, "vol01").numbers == {plan.takes[0].line_key: 1}
    assert "1 retake(s) asked" in capsys.readouterr().out


@pytest.mark.parametrize("name", ["DOUBTFUL_PROBABILITY", "SURE_PROBABILITY", "RETAKE_WEIGHT"])
def test_the_thresholds_are_named(name):
    assert hasattr(audit, name)


def test_a_stored_take_is_audited_from_its_record(tmp_path):
    project, plan = made_volume(tmp_path)
    assert cache.is_made(project.root, plan.takes[0].key)
