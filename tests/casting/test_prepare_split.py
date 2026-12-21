"""The checks of a reference split into pieces (length, end and text, two voices), and the
order of the refusals of ``add_reference`` before any work, fixed before the split."""

import json

import pytest
from fake_reference_session import Sessions

from fullcast.casting import prepare
from fullcast.casting.prepare import (
    Levels,
    PrepareError,
    add_reference,
    end_and_text_findings,
    final_findings,
    length_findings,
)
from fullcast.languages import get_language
from fullcast.quality.transcript import Word

EN = get_language("en")
FRAME = 0.02
LENGTH_CODES = {"too_short", "short", "long"}


def levels(seconds: float, *, tail_db: float = -70.0) -> Levels:
    """Speech at -18 dB over the middle, pauses at -70 dB, the last frame at ``tail_db``."""
    count = round(seconds / FRAME)
    db = [-18.0 if 0.5 <= (n + 0.5) * FRAME < seconds - 1.0 else -70.0 for n in range(count)]
    db[-1] = tail_db
    return Levels(FRAME, tuple(db), seconds)


def words(text: str, seconds: float) -> list[Word]:
    tokens = text.split()
    step = (seconds - 1.5) / len(tokens)
    return [Word(" " + t, 0.5 + n * step, 0.5 + (n + 0.8) * step, 0.9)
            for n, t in enumerate(tokens)]  # fmt: skip


CASES = {
    "three_seconds": dict(heard=words("one two three.", 3.0), levels=levels(3.0)),
    "six_seconds": dict(heard=words("one two three four.", 6.0), levels=levels(6.0)),
    "long": dict(heard=words("so one two three four.", 25.0), levels=levels(25.0)),
    "loud_end": dict(heard=words("One two three four.", 10.0), levels=levels(10.0, tail_db=-20)),
    "given_no_end": dict(
        heard=words("One two three four", 10.0),
        levels=levels(10.0),
        text="One two three four",
        given=True,
    ),  # fmt: skip
}


def split(case: dict, distance: float | None, start_rule: bool = True):
    args = dict(case)
    heard, found = args.pop("heard"), args.pop("levels")
    length = length_findings(found)
    rest = end_and_text_findings(heard, found, EN, expected_last=None, start_rule=start_rule,
                                 **args)  # fmt: skip
    return heard, found, args, length, rest


@pytest.mark.parametrize("name", sorted(CASES))
@pytest.mark.parametrize("distance", [None, 0.9])
def test_final_findings_is_the_three_pieces_in_order(name, distance):
    heard, found, args, length, rest = split(CASES[name], distance)
    errors, warnings = final_findings(heard, found, EN, expected_last=None,
                                      halves_distance=distance, **args)  # fmt: skip
    two = [] if distance is None else ["two_voices"]
    assert [f.code for f in errors] == [f.code for f in length[0] + rest[0]]
    assert [f.code for f in warnings] == [f.code for f in length[1] + rest[1]] + two
    assert errors == length[0] + rest[0]
    assert not {f.code for f in rest[0] + rest[1]} & LENGTH_CODES


def test_each_case_finds_what_it_is_about():
    codes = {name: [f.code for f in sum(split(case, None)[4], [])]
             for name, case in CASES.items()}  # fmt: skip
    assert [f.code for f in length_findings(CASES["three_seconds"]["levels"])[0]] == ["too_short"]
    assert [f.code for f in length_findings(CASES["six_seconds"]["levels"])[1]] == ["short"]
    assert [f.code for f in length_findings(CASES["long"]["levels"])[1]] == ["long"]
    assert "starts_mid_sentence" in codes["long"]
    assert "loud_end" in codes["loud_end"]
    assert "no_sentence_end" in codes["given_no_end"]


@pytest.mark.parametrize("name", sorted(CASES))
def test_without_the_start_rule_only_starts_mid_sentence_goes(name):
    *_, rest = split(CASES[name], None)
    *_, without = split(CASES[name], None, start_rule=False)
    assert without[0] == rest[0]
    assert without[1] == [f for f in rest[1] if f.code != "starts_mid_sentence"]


# -- the order of the refusals before any work -----------------------------------------------


@pytest.fixture
def sessions():
    return Sessions()


def recording(tmp_path):
    path = tmp_path / "raw" / "take.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"seconds": 12.0, "words": [], "loud": []}), encoding="utf-8")
    return path


def write_cast(project, content):
    text = content if isinstance(content, str) else json.dumps(content)
    (project.root / "cast.json").write_text(text, encoding="utf-8")


def refusal(project, tmp_path, sessions, **kwargs):
    with pytest.raises(prepare.FullcastError) as error:
        add_reference(project, kwargs.pop("voice", "Ilse"), "calm", recording(tmp_path),
                      session=sessions, **kwargs)  # fmt: skip
    assert sessions.made == []
    return error.value


def test_a_bad_window_comes_before_a_faulty_cast_file(project, tmp_path, sessions):
    write_cast(project, "{not json")
    error = refusal(project, tmp_path, sessions, start=5.0, end=2.0)
    assert isinstance(error, PrepareError) and error.codes == ["bad_window"]


def test_a_borrowing_voice_comes_before_a_text_without_end(project, tmp_path, sessions):
    write_cast(project, {"voices": {"Ilse": {"refs": {}}, "Brann": {"same_as": "Ilse"}}})
    error = refusal(project, tmp_path, sessions, voice="Brann", text="no end here")
    assert "same_as" in str(error) and error.codes == []


def test_a_text_without_end_comes_before_a_timbre_only_voice(project, tmp_path, sessions):
    write_cast(project, {"voices": {"Ilse": {"timbre_only": True}}})
    error = refusal(project, tmp_path, sessions, text="no end here")
    assert error.codes == ["text_no_sentence_end"]


def test_an_empty_text_comes_before_a_file_taken(project, tmp_path, sessions):
    write_cast(project, {"voices": {"Brann": {"refs": {"calm": "voices/brann/calm.wav"}}}})
    error = refusal(project, tmp_path, sessions, text="   ", target="voices/brann/calm.wav")
    assert error.codes == ["text_empty"]


# -- the pieces called alone ------------------------------------------------------------------


def test_prepare_target_and_write_reference_write_what_add_reference_writes(project, tmp_path,
                                                                           sessions):  # fmt: skip
    from fake_reference_session import spoken, write_recording

    raw = write_recording(tmp_path / "raw" / "minute.json",
                          **spoken(*["One two three four five six seven eight."] * 6))  # fmt: skip
    write_cast(project, {"voices": {"Ilse": {"refs": {}, "approved": True}}})
    added = add_reference(project, "Ilse", "calm", raw, session=sessions)
    by_add = json.loads((project.root / "cast.json").read_text(encoding="utf-8"))

    goal = prepare.prepare_target(project, "Ilse", "anger", volume=None, target=None)
    assert goal.relative == "voices/ilse/anger.wav" and goal.previous is None
    assert goal.final == project.root / "voices" / "ilse" / "anger.wav"
    assert goal.targets == (goal.final, goal.transcript, prepare.record_path(goal.final))
    assert goal.text is None and goal.timbre_only is False
    staged = tmp_path / "anger.wav"
    staged.write_bytes(added.path.read_bytes())
    seen = []
    replaced, leftovers = prepare.write_reference(
        project, goal, staged, "One two.", {"seconds": 1.0}, voice_change=seen.append
    )
    assert (replaced, leftovers) == (False, [])
    data = json.loads((project.root / "cast.json").read_text(encoding="utf-8"))
    assert data["voices"]["Ilse"]["refs"] == {**by_add["voices"]["Ilse"]["refs"],
                                              "anger": "voices/ilse/anger.wav"}  # fmt: skip
    assert seen == [data["voices"]["Ilse"]]
    assert goal.final.read_bytes() == added.path.read_bytes()
    assert goal.transcript.read_text(encoding="utf-8") == "One two."
    assert prepare.reference_record(goal.final) == {"seconds": 1.0}
    again = prepare.prepare_target(project, "Ilse", "anger", volume=None, target=None)
    assert again.previous == "voices/ilse/anger.wav"
