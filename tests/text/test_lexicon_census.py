"""fullcast lexicon census: the foreign words of a volume that nothing respells yet, listed in
a file; the screen shows counts only."""

import json

import pytest

from check_builder import french_project
from fullcast import cli
from fullcast.annotation.model import Annotation, Segment, annotation_to_json
from fullcast.languages import get_language

# common French words with the shape of romaji; "Samedi" capitalised: the case is ignored
LISTED = ["banane", "Samedi", "domino", "ramener", "dominer", "bonne", "mine"]

PLANTED = ("sensei", "kitsune", "tsunami", "sono-mama")
# every one of these has the shape, but is not to be listed
EXCUSED = (
    "banane samedi domino bonne-mine ramena domina yaaaa ume sakura "
    "Nanami Nanami-chan Hikaru Kazuma"
)


def _segment(ident: str, text: str, **fields) -> Segment:
    return Segment(ident, int(ident), "narr", text, voice="narrator", family="calm", **fields)


def _annotate(project, volume: str, chapter: str, *segments: Segment) -> None:
    path = project.annotations_dir / volume / f"{chapter}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    annotation = Annotation(volume, chapter, "fr", "x", segments)
    path.write_text(annotation_to_json(annotation), encoding="utf-8")


def _text(project, volume: str, chapter: str, text: str) -> None:
    folder = project.text_dir / volume
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{chapter}.txt").write_text(text, encoding="utf-8")


def work(tmp_path, *, read_up_to="vol02"):
    project = french_project(tmp_path, read_up_to=read_up_to)
    root = project.root
    characters = json.loads((root / "characters.json").read_text(encoding="utf-8"))
    characters["characters"].append({"name": "Hikaru", "aliases": ["Nanami"], "voices": "Kazuma"})
    (root / "characters.json").write_text(json.dumps(characters), encoding="utf-8")
    cast = json.loads((root / "cast.json").read_text(encoding="utf-8"))
    cast["voices"]["Kazuma"] = {"refs": {"calm": "voices/kazuma/calm.wav"}}
    (root / "cast.json").write_text(json.dumps(cast), encoding="utf-8")
    with (root / "lexicon.tsv").open("a", encoding="utf-8") as handle:
        handle.write("\\bsakura\\b\tsakoura\nle matsuri\\b\tle matsouri\n")
    (tmp_path / "words.txt").write_text("\n".join(LISTED) + "\n", encoding="utf-8")
    return project


def census(tmp_path, project, *volumes, source="ja", words="words.txt"):
    return cli.main(["lexicon", "census", *volumes, "--from", source, "--words",
                     str(tmp_path / words), "--project", str(project.root)])  # fmt: skip


def rows(path):
    lines = path.read_text(encoding="utf-8").split("\n")
    assert lines[0] == "word\tcount\tchapters\texample" and lines[-1] == ""
    return [line.split("\t") for line in lines[1:-1]]


def no_planted_word(capsys):
    out, err = capsys.readouterr()
    shown = (out + err).lower()
    assert not [w for w in PLANTED if w in shown]
    return out


def test_the_words_of_a_volume_and_their_count(tmp_path, capsys):
    project = work(tmp_path)
    _annotate(
        project, "vol01", "01",
        _segment("0001", f"Le Sensei dit\tà tous :\n{EXCUSED}, le matsuri."),
        _segment("0002", "Un kitsune, deux Kitsune, et le sensei."),
        _segment("0003", "Un shogun caché.", ignore=True),
    )  # fmt: skip
    _annotate(project, "vol01", "02", _segment("0001", "La sono-mama, le sensei et sensei-là."))
    assert census(tmp_path, project, "vol01") == 0
    out = no_planted_word(capsys)
    assert "3 word(s), 6 occurrence(s), 1 volume(s)" in out
    assert "build/lexicon/census/vol01.tsv" in out
    found = rows(project.root / "build" / "lexicon" / "census" / "vol01.tsv")
    # most frequent first, then by word; grouped in lower case
    assert [r[:3] for r in found] == [
        ["sensei", "3", "vol01/01 vol01/02"],
        ["kitsune", "2", "vol01/01"],
        ["sono-mama", "1", "vol01/02"],
    ]
    assert found[0][3].startswith("Le Sensei dit à tous : banane")
    assert len(found[0][3]) <= len("sensei") + 100


def test_a_chapter_not_annotated_is_read_and_volumes_are_counted_together(tmp_path, capsys):
    project = work(tmp_path)
    _text(project, "vol01", "01", "Le tsunami arriva.\n\nUn autre Tsunami.\n")
    _annotate(project, "vol02", "01", _segment("0001", "Encore un tsunami."))
    words = (tmp_path / "words.txt").read_bytes()
    lexicon = (project.root / "lexicon.tsv").read_bytes()
    assert census(tmp_path, project, "vol02", "vol01") == 0
    assert "1 word(s), 3 occurrence(s), 2 volume(s)" in no_planted_word(capsys)
    found = rows(project.root / "build" / "lexicon" / "census" / "vol01_vol02.tsv")
    assert found[0][:3] == ["tsunami", "3", "vol01/01 vol02/01"]
    assert (tmp_path / "words.txt").read_bytes() == words
    assert (project.root / "lexicon.tsv").read_bytes() == lexicon


@pytest.mark.parametrize(
    ("volumes", "name"), [(["vol03"], "vol03"), (["vol01", "vol03"], "vol01_vol03")]
)
def test_past_read_up_to_the_file_is_private(tmp_path, capsys, volumes, name):
    project = work(tmp_path)
    for volume in volumes:
        _annotate(project, volume, "01", _segment("0001", "Le kitsune et le sensei."))
    assert census(tmp_path, project, *volumes) == 0
    out = no_planted_word(capsys)
    assert f"build/private/lexicon/census/{name}.tsv" in out
    assert len(rows(project.private_dir / "lexicon" / "census" / f"{name}.tsv")) == 2
    assert not (project.root / "build" / "lexicon" / "census").exists()


@pytest.mark.parametrize(
    ("volume", "source", "words", "code"),
    [
        ("vol01", "ja", "absent.txt", "words"),
        ("vol01", "ja", "empty.txt", "words"),
        ("vol01", "ja", "latin1.txt", "words"),
        ("vol01", "zz", "words.txt", "unknown_source"),
        ("vol02", "ja", "words.txt", "no_chapter"),
    ],
)
def test_refusals_write_nothing(tmp_path, capsys, volume, source, words, code):
    project = work(tmp_path)
    _annotate(project, "vol01", "01", _segment("0001", "Le kitsune."))
    (tmp_path / "empty.txt").write_text("\n \n", encoding="utf-8")
    (tmp_path / "latin1.txt").write_bytes("été\n".encode("latin-1"))
    assert census(tmp_path, project, volume, source=source, words=words) == 1
    assert code in capsys.readouterr().err
    assert not (project.root / "build" / "lexicon").exists()
    assert not (project.private_dir / "lexicon").exists()


def test_a_derived_form_is_a_word_in_french_only():
    assert get_language("fr").is_word("ramena", {"ramener"})
    assert not get_language("en").is_word("ramena", {"ramener"})
    # a radical of 3 letters or more
    assert not get_language("fr").is_word("loa", {"lo"})
