"""``check_volume`` and ``fullcast check``: every fault found at once, a clean work silent."""

import json

from check_builder import Chapter, clean_chapter, french_project
from fullcast import cli
from fullcast.annotation.checks import check_volume

STORY_WORDS = ("Odile", "Hugues", "Bastien", "désolé", "maison", "auberge", "ODILE")


def run(capsys, *argv):
    code = cli.main(list(argv))
    out = capsys.readouterr()
    return code, out.out + out.err


def checks(findings):
    return sorted({f.check for f in findings})


def test_a_clean_work_raises_nothing(tmp_path, capsys):
    project = french_project(tmp_path)
    clean_chapter().write(project, "vol01", "01")
    report = check_volume(project, "vol01")
    assert (report.errors, report.warnings, report.skipped) == ([], [], [])
    code, out = run(capsys, "check", "vol01", "--project", str(project.root))
    assert code == 0, out
    assert "vol01: 0 error(s), 0 warning(s), 0 accepted" in out


def faulty_work(tmp_path):
    project = french_project(tmp_path)
    clean_chapter().write(project, "vol01", "01")  # teaches Odile f, Hugues m
    (
        Chapter()
        .narration("Chapitre deux")
        .narration("ODILE ENTRA sans frapper.")  # capitals
        .line("Hugues", "Assez !", "s’écria Odile.")  # name
        .line("Odile", "Oui.", "répondis-je.")  # first_person
        .line("Hugues", "Non.", "dit-elle.")  # gender
        .line("Odile", "Je suis désolé.", None)  # agreement
        .line("Odile", "ODILE !", None)  # variant
        .narration("Il vit la maison.")  # elision: la auberge
        .line("Corentin", "Qui va là ?", None)  # unknown voice, no cast: errors
        .write(project, "vol01", "02")
    )
    folder = project.annotations_dir / "vol01"
    (folder / "03.json").write_text("{ broken", encoding="utf-8")  # unreadable
    (project.text_dir / "vol01" / "04.txt").write_text(
        "Chapitre quatre\n", "utf-8"
    )  # no annotation
    return project


def test_every_fault_at_once(tmp_path, capsys):
    project = faulty_work(tmp_path)
    report = check_volume(project, "vol01")
    assert checks(report.warnings) == [
        "agreement",
        "capitals",
        "elision",
        "first_person",
        "gender",
        "name",
        "variant",
    ]
    assert {"unknown_voice", "unreadable", "not_annotated", "cast_voice"} <= set(
        checks(report.errors)
    )
    # the broken chapter 03 hides nothing of chapter 02
    assert all(f.where.startswith("02") for f in report.warnings)
    code, out = run(capsys, "check", "vol01", "--project", str(project.root))
    assert code == 1
    assert "s’écria Odile" in out and "[key " in out  # vol01 is read: details shown


def test_warnings_only_exit_zero(tmp_path, capsys):
    project = french_project(tmp_path)
    clean_chapter().line("Hugues", "Non.", "dit-elle.").write(project, "vol01", "01")
    code, out = run(capsys, "check", "vol01", "--project", str(project.root))
    assert code == 0, out
    assert "1 warning(s)" in out


def test_a_language_without_tag_rules_skips_and_says_so(tmp_path, capsys):
    project = french_project(tmp_path, language="en")
    clean_chapter().write(project, "vol01", "01")
    report = check_volume(project, "vol01")
    assert any("attribution checks" in note and "en" in note for note in report.skipped)
    assert any("elision check" in note for note in report.skipped)
    code, out = run(capsys, "check", "vol01", "--project", str(project.root))
    assert "note: attribution checks: language en has no speech tag rules" in out


def test_a_faulty_lexicon_is_an_error_and_the_rest_still_runs(tmp_path):
    project = french_project(tmp_path)
    clean_chapter().line("Hugues", "Non.", "dit-elle.").write(project, "vol01", "01")
    (project.root / "lexicon.tsv").write_text("(Odile\tx\n", encoding="utf-8")
    report = check_volume(project, "vol01")
    assert checks(report.errors) == ["lexicon_file"]
    assert checks(report.warnings) == ["gender"]


def test_a_malformed_cast_is_an_error_and_the_rest_still_runs(tmp_path):
    project = french_project(tmp_path)
    clean_chapter().line("Hugues", "Non.", "dit-elle.").write(project, "vol01", "01")
    (project.root / "cast.json").write_text(json.dumps({"voices": {"x": 3}}), "utf-8")
    report = check_volume(project, "vol01")
    assert checks(report.errors) == ["cast_file"]
    assert checks(report.warnings) == ["gender"]


def test_kept_sections_of_chapters_toml_decide_the_chapters(tmp_path):
    project = french_project(tmp_path)
    clean_chapter().write(project, "vol01", "01")
    (project.text_dir / "vol01" / "02.txt").write_text("Copyright\n", "utf-8")
    (project.text_dir / "vol01" / "chapters.toml").write_text(
        '[[section]]\nnumber = "01"\nkept = true\nfile = "01.txt"\n\n'
        '[[section]]\nnumber = "02"\nkept = false\nfile = "02.txt"\n',
        "utf-8",
    )
    assert check_volume(project, "vol01").errors == []


def test_spoiler_boundary_restricted_volume_shows_counts_only(tmp_path, capsys):
    project = faulty_work(tmp_path)
    for path in (project.root / "annotations" / "vol01").glob("*"):
        target = project.root / "annotations" / "vol03" / path.name
        target.parent.mkdir(exist_ok=True)
        target.write_text(path.read_text("utf-8").replace("vol01", "vol03"), "utf-8")
    for path in (project.root / "text" / "vol01").glob("*"):
        target = project.root / "text" / "vol03" / path.name
        target.parent.mkdir(exist_ok=True)
        target.write_text(path.read_text("utf-8"), "utf-8")
    code, out = run(capsys, "check", "vol03", "--project", str(project.root))
    assert code == 1
    assert "build/private/" in out
    for word in STORY_WORDS:
        assert word not in out


def test_spoiler_boundary_genders_learned_past_it_never_show(tmp_path, capsys):
    project = french_project(tmp_path)
    # in vol01, Odile has a single tag: no gender can be learned from what was read
    Chapter().narration("Chapitre").line("Odile", "Je suis désolée.", "dit-elle.").write(
        project, "vol01", "01"
    )
    # vol03, past read_up_to, makes Odile a man: the vol01 line now disagrees
    tags = Chapter().narration("Chapitre")
    for _ in range(5):
        tags.line("Odile", "Oui.", "dit-il.")
    tags.write(project, "vol03", "01")
    report = check_volume(project, "vol01")
    assert [(f.check, f.beyond) for f in report.warnings] == [
        ("gender", True),
        ("agreement", True),
    ]
    code, out = run(capsys, "check", "vol01", "--project", str(project.root))
    assert "2 warning(s) rely on volumes past read_up_to" in out
    assert "désolée" not in out and "dit-elle" not in out


def test_spoiler_boundary_a_name_heard_only_past_it_never_shows(tmp_path, capsys):
    project = french_project(tmp_path)
    characters = json.loads((project.root / "characters.json").read_text("utf-8"))
    characters["characters"].append({"name": "Corentin", "aliases": ["le Héraut"], "voices": "C"})
    (project.root / "characters.json").write_text(json.dumps(characters), "utf-8")
    # in vol01 the herald is a stranger; only vol03 tells who he is
    Chapter().narration("Chapitre").line("Odile", "Silence !", "lança le Héraut.").write(
        project, "vol01", "01"
    )
    Chapter().narration("Chapitre").line("Corentin", "Me voici.", None).write(
        project, "vol03", "01"
    )
    report = check_volume(project, "vol01")
    assert [(f.check, f.beyond) for f in report.warnings if f.check == "name"] == [("name", True)]
    code, out = run(capsys, "check", "vol01", "--project", str(project.root))
    assert "Héraut" not in out and "Silence" not in out


def test_without_a_narrator_the_first_person_check_says_where_it_runs(tmp_path):
    project = french_project(tmp_path)
    characters = json.loads((project.root / "characters.json").read_text("utf-8"))
    del characters["narrator"]
    (project.root / "characters.json").write_text(json.dumps(characters), "utf-8")
    clean_chapter().line("Odile", "Oui.", "répondis-je.").write(project, "vol01", "01")
    report = check_volume(project, "vol01")
    assert report.warnings == []
    assert any("first-person tags" in note for note in report.skipped)
    # a new reader read this note as a fault to fix before approval: it says it is not one
    note = next(n for n in report.skipped if "first-person tags" in n)
    assert "nothing else depends on it" in note


def test_a_chapter_text_that_is_not_utf8_is_one_error_among_the_findings(tmp_path):
    project = french_project(tmp_path)
    clean_chapter().line("Hugues", "Non.", "dit-elle.").write(project, "vol01", "01")
    clean_chapter().write(project, "vol01", "02")
    (project.text_dir / "vol01" / "02.txt").write_bytes(b"Chapitre \xff\n")
    report = check_volume(project, "vol01")
    assert checks(report.errors) == ["unreadable"]
    assert checks(report.warnings) == ["gender"]


def test_a_malformed_json_chapter_says_where(tmp_path):
    project = french_project(tmp_path)
    clean_chapter().write(project, "vol01", "01")
    (project.annotations_dir / "vol01" / "01.json").write_text('{\n  "format": 1,\n  oops\n}')
    report = check_volume(project, "vol01")
    assert "line 3, column 3" in report.errors[0].message


def test_a_slow_lexicon_rule_is_a_warning_with_its_line(tmp_path, monkeypatch):
    import fullcast.annotation.lexicon_checks as module

    monkeypatch.setattr(module, "SLOW_RULE_SECONDS", -1.0)
    project = french_project(tmp_path)
    clean_chapter().write(project, "vol01", "01")
    slow = [f for f in check_volume(project, "vol01").warnings if f.check == "lexicon_slow"]
    assert [f.where for f in slow] == ["lexicon.tsv line 1", "lexicon.tsv line 2"]


def test_check_and_cast_check_agree_on_the_reference_warnings(tmp_path, capsys):
    """``fullcast check`` said "0 warning(s)" while ``cast check`` listed warnings about the
    reference recordings: it now gives their count and where to read them."""
    import re

    from fullcast.casting.prepare import file_sha, record_path

    project = french_project(tmp_path)
    clean_chapter().write(project, "vol01", "01")
    ref = project.root / "voices" / "odile" / "calm.wav"
    record = {"sha256": file_sha(ref), "errors": [],
              "warnings": [{"code": "short", "message": "6.5 s, under 8 s"}]}  # fmt: skip
    record_path(ref).write_text(json.dumps(record), encoding="utf-8")
    code, cast_out = run(capsys, "cast", "check", "vol01", "--project", str(project.root))
    found = re.search(r"references: (\d+) problem\(s\), (\d+) warning\(s\)", cast_out)
    problems, warnings = int(found.group(1)), int(found.group(2))
    assert warnings >= 1
    code, out = run(capsys, "check", "vol01", "--project", str(project.root))
    assert code == 0, out
    assert (
        f"vol01: the references of the volume have {problems} problem(s) and {warnings} "
        "warning(s) in `fullcast cast check vol01`: read them there"
    ) in out


def test_regression_unmatched_override(tmp_path, capsys):
    project = french_project(tmp_path)
    for volume in ("vol01", "vol03"):
        Chapter().narration("Doucement.", pronounce=(("Absent", "Secret"),)).write(
            project, volume, "01"
        )
        code, out = run(capsys, "check", volume, "--project", str(project.root))
        assert "1 warning" in out
        if volume == "vol01":
            assert "pronounce" in out and "01/0001" in out
        else:
            assert "Secret" not in out and "01/0001" not in out


def test_regression_annotation_language(tmp_path):
    project = french_project(tmp_path)
    clean_chapter().write(project, "vol01", "01")
    path = project.annotations_dir / "vol01/01.json"
    data = json.loads(path.read_text("utf8"))
    data["language"] = "en"
    path.write_text(json.dumps(data))
    assert "language" in checks(check_volume(project, "vol01").errors)


def test_an_annotated_chapter_not_kept_is_a_warning_and_is_not_checked(tmp_path, capsys):
    project = french_project(tmp_path)
    clean_chapter().write(project, "vol01", "01")
    clean_chapter().write(project, "vol01", "02")
    (project.text_dir / "vol01" / "chapters.toml").write_text(
        '[[section]]\nnumber = "01"\nfile = "01.txt"\nkept = true\n'
        '[[section]]\nnumber = "02"\nfile = "02.txt"\nkept = false\n',
        encoding="utf-8",
    )
    report = check_volume(project, "vol01")
    assert report.errors == [] and checks(report.warnings) == ["not_kept"]
    assert report.warnings[0].where == "02" and report.chapters == {"01"}
    code, out = run(capsys, "check", "vol01", "--project", str(project.root))
    assert code == 0 and "kept = false" in out
