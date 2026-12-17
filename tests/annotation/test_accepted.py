"""``checks_accepted.tsv``: a warning settled once is counted, not listed."""

from check_builder import clean_chapter, french_project
from fullcast import cli
from fullcast.annotation.accepted import parse_accepted
from fullcast.annotation.checks import check_volume


def run(capsys, *argv):
    code = cli.main(list(argv))
    out = capsys.readouterr()
    return code, out.out + out.err


def gender_work(tmp_path, *extra):
    project = french_project(tmp_path)
    chapter = clean_chapter().line("Hugues", "Non.", "dit-elle.")
    for voice, words, tag in extra:
        chapter.line(voice, words, tag)
    chapter.write(project, "vol01", "01")
    return project


def accept(project, *lines):
    body = "# check\twhere\tkey\tnote\n" + "".join("\t".join(line) + "\n" for line in lines)
    (project.root / "checks_accepted.tsv").write_text(body, encoding="utf-8")


def test_an_accepted_warning_is_counted_not_listed(tmp_path, capsys):
    project = gender_work(tmp_path)
    key = check_volume(project, "vol01").warnings[0].key
    accept(project, ("gender", "vol01/01", key, "Hugues imitates his sister here"))
    report = check_volume(project, "vol01")
    assert (report.warnings, report.accepted) == ([], 1)
    code, out = run(capsys, "check", "vol01", "--project", str(project.root))
    assert "0 warning(s), 1 accepted" in out and "dit-elle" not in out


def test_star_scope_settles_in_every_volume_and_chapter_scope_only_its_chapter(tmp_path):
    project = gender_work(tmp_path)
    key = check_volume(project, "vol01").warnings[0].key
    accept(project, ("gender", "vol01/02", key, "another chapter"))
    assert len(check_volume(project, "vol01").warnings) == 2  # the warning and the unused line
    accept(project, ("gender", "*", key, "everywhere"))
    assert check_volume(project, "vol01").warnings == []


def test_the_key_survives_renumbering_but_not_reattribution(tmp_path):
    project = gender_work(tmp_path)
    first = check_volume(project, "vol01").warnings[0]
    key = first.key
    accept(project, ("gender", "vol01/1", key, "settled"))  # chapters match by number
    assert check_volume(project, "vol01").accepted == 1
    # paragraphs added before it renumber every segment: the key stays
    project2 = french_project(tmp_path / "b")
    chapter = clean_chapter("Il pleuvait.", "Le vent soufflait.")
    chapter.line("Hugues", "Non.", "dit-elle.").write(project2, "vol01", "01")
    moved = check_volume(project2, "vol01").warnings[0]
    assert moved.key == key and moved.where != first.where
    # the same words given to another voice: another key
    project3 = gender_work(
        tmp_path / "c",
        ("Odile", "Assez !", "s’écria Bastien."),
        ("Hugues", "Assez !", "s’écria Bastien."),
    )
    names = [f.key for f in check_volume(project3, "vol01").warnings if f.check == "name"]
    assert len(names) == 2 and names[0] != names[1]


def test_an_unused_line_is_reported_by_its_number_only(tmp_path, capsys):
    project = gender_work(tmp_path)
    accept(project, ("name", "vol01/01", "0123456789ab", "a fixed line"))
    report = check_volume(project, "vol01")
    unused = [f for f in report.warnings if f.check == "accepted_unused"]
    assert [f.where for f in unused] == ["checks_accepted.tsv line 2"]
    assert unused[0].details is None


def test_star_lines_are_reported_unused_by_check_all_only(tmp_path, capsys):
    project = gender_work(tmp_path)
    accept(project, ("name", "*", "0123456789ab", "a fixed line"))
    assert not any(f.check == "accepted_unused" for f in check_volume(project, "vol01").warnings)
    code, out = run(capsys, "check", "--all", "--project", str(project.root))
    assert "checks_accepted.tsv line 2 settles no warning any more" in out


def test_faulty_lines_are_errors_with_their_number():
    text = (
        "# comment\n"
        "gender\tvol01/01\t0123456789ab\tok\n"
        "gender\tvol01/01\t0123456789ab\n"
        "loud\tvol01/01\t0123456789ab\tnote\n"
        "gender\tvolume one\t0123456789ab\tnote\n"
        "gender\t*\tnot-a-key\tnote\n"
        "gender\t*\t0123456789ab\t \n"
    )
    lines, faults = parse_accepted(text)
    assert [a.line for a in lines] == [2]
    assert [f.where for f in faults] == [f"checks_accepted.tsv line {n}" for n in (3, 4, 5, 6, 7)]
    assert all(f.severity == "error" for f in faults)


def test_only_the_seven_checks_can_be_accepted(tmp_path):
    _, faults = parse_accepted("uncertain\t*\t0123456789ab\tnote\n")
    assert len(faults) == 1


def test_an_accepted_file_that_is_not_utf8_is_an_error(tmp_path):
    project = gender_work(tmp_path)
    (project.root / "checks_accepted.tsv").write_bytes(b"gender\t*\t0123456789ab\tnot\xe9\n")
    report = check_volume(project, "vol01")
    assert [f.check for f in report.errors] == ["accepted_file"]
    assert [f.check for f in report.warnings] == ["gender"]


def test_a_line_whose_check_did_not_run_is_not_called_unused(tmp_path):
    project = gender_work(tmp_path)
    accept(
        project,
        ("variant", "vol01/01", "0123456789ab", "kept"),
        ("name", "vol01/02", "0123456789ab", "kept"),
    )
    # a faulty lexicon: no lexicon check ran
    (project.root / "lexicon.tsv").write_text("(broken\tx\n", encoding="utf-8")
    # chapter 02 does not load: no attribution check ran on it
    (project.annotations_dir / "vol01" / "02.json").write_text("{", encoding="utf-8")
    (project.text_dir / "vol01" / "02.txt").write_text("Chapitre\n", encoding="utf-8")
    report = check_volume(project, "vol01")
    assert not any(f.check == "accepted_unused" for f in report.warnings)


def test_a_line_for_a_check_the_language_lacks_is_not_called_unused(tmp_path):
    from check_builder import french_project as make

    project = make(tmp_path, language="en")
    clean_chapter().write(project, "vol01", "01")
    accept(project, ("gender", "vol01/01", "0123456789ab", "kept"))
    report = check_volume(project, "vol01")
    assert not any(f.check == "accepted_unused" for f in report.warnings)


def test_star_lines_are_not_called_unused_when_a_volume_did_not_run_the_check(tmp_path, capsys):
    project = gender_work(tmp_path)
    accept(project, ("variant", "*", "0123456789ab", "kept"))
    (project.root / "lexicon.tsv").write_text("(broken\tx\n", encoding="utf-8")
    code, out = run(capsys, "check", "--all", "--project", str(project.root))
    assert "settles no warning" not in out


def test_accepted_lines_are_not_called_unused_when_chapters_toml_is_faulty(tmp_path):
    project = gender_work(tmp_path)
    accept(project, ("gender", "vol01/01", "0123456789ab", "kept"))
    (project.text_dir / "vol01" / "chapters.toml").write_text("[[[", encoding="utf-8")
    report = check_volume(project, "vol01")
    assert any(f.check == "chapters_file" for f in report.errors)
    assert not any(f.check == "accepted_unused" for f in report.warnings)


def test_attribution_lines_are_not_called_unused_when_characters_json_is_faulty(tmp_path):
    project = gender_work(tmp_path)
    accept(project, ("gender", "vol01/01", "0123456789ab", "kept"))
    (project.root / "characters.json").write_text("{", encoding="utf-8")
    report = check_volume(project, "vol01")
    assert any(f.check == "characters_file" for f in report.errors)
    assert not any(f.check == "accepted_unused" for f in report.warnings)


def test_star_lines_are_not_called_unused_when_chapters_toml_is_faulty(tmp_path, capsys):
    project = gender_work(tmp_path)
    accept(project, ("gender", "*", "0123456789ab", "kept"))
    (project.text_dir / "vol01" / "chapters.toml").write_text("[[[", encoding="utf-8")
    code, out = run(capsys, "check", "--all", "--project", str(project.root))
    assert "settles no warning" not in out
