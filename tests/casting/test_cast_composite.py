"""add_composite: a reference made of several parts, cut, checked, joined and written."""

import json

import pytest

from fake_cast_session import spoken, write_recording
from fake_media_session import FakeMediaSession
from fullcast.casting import prepare
from fullcast.casting.prepare import PrepareError, TableReference, TableRow, reference_record
from fullcast.media.config import ReferenceSettings
from fullcast.session import ItemResult

SETTINGS = ReferenceSettings()
SECRET = "/hidden/serie-s9-e07.mkv"


def recording(folder, name, *sentences, voice="A", **kwargs):
    data = spoken(*sentences, **kwargs)
    voices = [[0.0, data["seconds"], voice]]
    return write_recording(folder / name, voices=voices, **data)


def reference(*rows, voice="Ilse", key="calm", timbre=None):
    made = tuple(
        TableRow(10 + n, voice, key, path, part=n + 1, **options)
        for n, (path, options) in enumerate(rows)
    )
    return TableReference(voice, key, made, None, timbre)


def add(project, ref, worker=None, volume=None):
    worker = worker or FakeMediaSession(project, volume or "vol00")
    return prepare.add_composite(project, ref, volume=volume, worker=worker, settings=SETTINGS)


def cast(project):
    path = project.root / "cast.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}


def refused(project, ref, worker=None, volume=None):
    before = cast(project)
    with pytest.raises(PrepareError) as error:
        add(project, ref, worker, volume)
    assert cast(project) == before
    assert not (project.root / "voices" / "ilse").exists()
    assert not any((project.root / prepare.TMP_DIR).glob("*"))  # the work files removed
    return error.value


def test_three_parts_make_one_reference(project, tmp_path):
    a = recording(tmp_path, "a.json", "One two three four five six.")
    b = recording(tmp_path, "b.json", "Seven eight nine ten eleven twelve.")
    c = recording(tmp_path, "c.json", "We ride at dawn.")  # the last part: about 2 s
    result = add(project, reference((c, {"gap": 0.12}), (a, {}), (b, {"gap": None})))
    # the order is the parts' (the rows built here: c, a, b ranks 1, 2, 3)
    assert result.parts == 3 and not result.errors
    text = (project.root / "voices/ilse/calm.txt").read_text(encoding="utf-8")
    # under gap_same_sentence the sentence goes on; the parts' texts in their order
    tail = "Seven eight nine ten eleven twelve."
    assert text == f"We ride at dawn. One two three four five six. {tail}"
    record = reference_record(project.root / "voices/ilse/calm.wav")
    assert record["destination"] is None and "window" not in record
    assert [(p["rank"], p["line"], p["text"]["source"]) for p in record["parts"]] == [
        (1, 10, "heard"), (2, 11, "heard"), (3, 12, "heard")
    ]  # fmt: skip
    assert [p["gap"] for p in record["parts"]] == [0.12, 0.35, 0.0]
    joined = json.loads((project.root / "voices/ilse/calm.wav").read_text(encoding="utf-8"))
    first = record["parts"][0]["window"]
    # the silence of each gap lies between the parts
    assert joined["seconds"] == pytest.approx(result.seconds)
    assert joined["seconds"] > sum(p["window"][1] - p["window"][0] for p in record["parts"])
    assert first[0] >= 0 and first[1] <= 3
    assert cast(project)["voices"]["Ilse"]["refs"]["calm"] == "voices/ilse/calm.wav"


def test_two_parts_and_a_part_inside_a_long_recording(project, tmp_path):
    long = recording(tmp_path, "long.json", "Five six seven eight nine ten.", lead=31.0, tail=20)
    end = recording(tmp_path, "end.json", "One two three four five six seven.")
    add(project, reference((long, {"start": 30.0, "end": 34.0}), (end, {})))
    (part, _) = reference_record(project.root / "voices/ilse/calm.wav")["parts"]
    assert 30.0 <= part["window"][0] < part["window"][1] <= 34.0


def test_a_part_of_another_voice_is_told_by_its_rank(project, tmp_path):
    a = recording(tmp_path, "a.json", "One two three four five six.")
    b = recording(tmp_path, "b.json", "Seven eight nine ten eleven twelve.", voice="B")
    c = recording(tmp_path, "c.json", "One two three four five six seven.")
    result = add(project, reference((a, {}), (b, {}), (c, {})))
    other = [w for w in result.warnings if w.code == "part_other_voice"]
    assert len(other) == 1 and "part 2" in other[0].message


def test_a_given_text_of_a_middle_part_needs_no_full_stop(project, tmp_path):
    a = recording(tmp_path, "a.json", "One two three four five six")
    c = recording(tmp_path, "c.json", "One two three four five six seven.")
    result = add(project, reference((a, {"text": "One two three four five six"}), (c, {})))
    record = reference_record(result.path)
    assert record["parts"][0]["text"]["source"] == "given"
    assert result.text.startswith("One two three four five six. One")


def test_the_last_part_text_must_end_a_sentence(project, tmp_path):
    a = recording(tmp_path, "a.json", "One two three four five six.")
    c = recording(tmp_path, "c.json", "One two three four five six seven")
    error = refused(project, reference((a, {}), (c, {"text": "One two three four five six"})))
    assert error.codes == ["text_no_sentence_end"] and "part 2 (line 11" in str(error)


def test_a_given_last_text_is_not_judged_on_its_last_word(project, tmp_path):
    a = recording(tmp_path, "a.json", "One two three four five six.")
    said = "One two three four five six seven eight nine ten eleven twelve thirteen"
    c = recording(tmp_path, "c.json", f"{said} fourteens.")
    given = f"{said} fourteen."
    result = add(project, reference((a, {}), (c, {"text": given})))
    assert result.text.endswith(given)


@pytest.mark.parametrize(
    ("make", "code", "rank"),
    [
        (lambda f: recording(f, "x.json", "Go."), "part_too_short", 1),
        (lambda f: write_recording(f / "x.json", seconds=3.0, words=[], loud=[]),
         "part_nothing_heard", 1),
    ],
)  # fmt: skip
def test_a_part_refused_refuses_the_reference(project, tmp_path, make, code, rank):
    bad = make(tmp_path)
    c = recording(tmp_path, "c.json", "One two three four five six seven.")
    error = refused(project, reference((bad, {}), (c, {})))
    assert error.codes == [code] and f"part {rank} (line 10 of the table)" in str(error)


def test_a_text_that_does_not_match_its_part_is_refused(project, tmp_path):
    a = recording(tmp_path, "a.json", "One two three four five six.")
    c = recording(tmp_path, "c.json", "One two three four five six seven.")
    error = refused(project, reference((a, {"text": "Nothing like what was said"}), (c, {})))
    assert error.codes == ["part_text_mismatch"] and "part 1" in str(error)


def test_a_last_part_without_a_clean_end_is_refused(project, tmp_path):
    a = recording(tmp_path, "a.json", "One two three four five six.")
    words = [[" We", 0.1, 0.5], [" ride", 0.55, 0.95], [" at", 1.0, 1.4]]
    c = write_recording(tmp_path / "c.json", seconds=2.0, words=words, loud=[[0.1, 2.0]])
    error = refused(project, reference((a, {}), (c, {})))
    assert error.codes == ["no_end"] and "part 2 (line 11" in str(error)


def test_a_joined_reference_under_five_seconds_is_refused(project, tmp_path):
    a = recording(tmp_path, "a.json", "One two three.")
    c = recording(tmp_path, "c.json", "Four five six.")
    assert refused(project, reference((a, {}), (c, {}))).codes == ["too_short"]


class Failing(FakeMediaSession):
    """The worker fails the cut of part 2, its text citing a media item's file."""

    def cut_audio(self, items):
        for item in items:
            if item.id == "part-2-window":
                yield ItemResult(item.id, item, error_code="failed", error=f"cannot read {SECRET}")
            else:
                yield from super().cut_audio([item])


@pytest.mark.parametrize("op", ["cut_audio", "media_join"])
def test_a_worker_failure_writes_nothing_and_keeps_its_text_in_the_details(project, tmp_path,
                                                                           op):  # fmt: skip
    a = recording(tmp_path, "a.json", "One two three four five six.")
    c = recording(tmp_path, "c.json", "One two three four five six seven.")
    if op == "cut_audio":
        worker = Failing(project, "vol03")
    else:
        failing = {("media_join", "reference"): ("failed", f"cannot read {SECRET}")}
        worker = FakeMediaSession(project, "vol03", item_errors=failing)
    error = refused(project, reference((a, {}), (c, {})), worker, volume="vol03")
    assert error.codes and SECRET not in str(error)
    assert SECRET in json.dumps(error.details) and error.volume == "vol03"


def test_timbre_only_on_a_new_voice_writes_no_text_and_sets_the_voice(project, tmp_path):
    a = recording(tmp_path, "a.json", "One two three four five six.")
    c = recording(tmp_path, "c.json", "One two three four five six seven.")
    result = add(project, reference((a, {}), (c, {}), timbre=True))
    assert result.text is None and not (project.root / "voices/ilse/calm.txt").exists()
    assert cast(project)["voices"]["Ilse"]["timbre_only"] is True
    record = reference_record(result.path)
    assert "transcript" not in record and record["parts"][0]["text"]["source"] == "none"


def test_timbre_only_on_a_voice_with_transcripts_is_refused(project, tmp_path):
    a = recording(tmp_path, "a.json", "One two three four five six.")
    c = recording(tmp_path, "c.json", "One two three four five six seven.")
    add(project, reference((a, {}), (c, {})))
    before = cast(project)
    with pytest.raises(PrepareError) as error:
        add(project, reference((a, {}), (c, {}), key="joy", timbre=True))
    assert error.value.codes == ["timbre_only_mismatch"] and cast(project) == before
    assert not (project.root / "voices/ilse/joy.wav").exists()
