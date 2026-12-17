import tomllib

import pytest

from epub_builder import build_epub, page
from fullcast.annotation.model import canonical_problems
from fullcast.text.chapters import ImportRefused, import_epub, load_chapters


def book(tmp_path, extra_chapter=""):
    return build_epub(
        tmp_path / "book.epub",
        [
            ("cover.xhtml", page("<p>Cover</p>")),
            ("contents.xhtml", page("<p>Contents</p><p>One</p>")),
            ("c1.xhtml", page("<p>The rain fell.</p><p>“Hello,” said Mara.</p>")),
            ("c2.xhtml", page("<h1>Two</h1><h1>Two</h1><p>Night came." + extra_chapter + "</p>")),
            ("about.xhtml", page("<p>About the author</p>")),
        ],
        nav_links=[
            ("contents.xhtml", "Contents"),
            ("c1.xhtml", "One"),
            ("c2.xhtml", "Two"),
            ("about.xhtml", "About the Author"),
        ],
    )


def test_import_writes_chapter_texts_and_chapters_toml(project, tmp_path):
    result = import_epub(project, book(tmp_path), "vol01")
    folder = project.text_dir / "vol01"
    assert (result.sections, result.kept) == (5, 2)
    entries = load_chapters(project, "vol01")
    assert [(e.number, e.title, e.kept, e.reason, e.file) for e in entries] == [
        ("01", "", False, "not_in_toc", "01.txt"),
        ("02", "Contents", False, "skipped_title", "02.txt"),
        ("03", "One", True, "chapter", "03.txt"),
        ("04", "Two", True, "chapter", "04.txt"),
        ("05", "About the Author", False, "skipped_title", "05.txt"),
    ]
    one = (folder / "03.txt").read_text(encoding="utf-8")
    assert one == "One\n\nThe rain fell.\n\n“Hello,” said Mara.\n"  # title read first
    two = (folder / "04.txt").read_text(encoding="utf-8")
    assert two == "Two\n\nNight came.\n"  # repeated heading dropped
    for name in ("01.txt", "03.txt", "04.txt"):
        assert canonical_problems((folder / name).read_text(encoding="utf-8")) == []
    toml = tomllib.loads((folder / "chapters.toml").read_text(encoding="utf-8"))
    assert toml["source"] == "../book.epub" or toml["source"].endswith("book.epub")
    assert toml["book_title"] == "Invented Book"


def test_identical_reimport_does_nothing(project, tmp_path):
    epub = book(tmp_path)
    import_epub(project, epub, "vol01")
    again = import_epub(project, epub, "vol01")
    assert again.unchanged and again.written == 0


def test_reimport_refuses_to_overwrite_human_changes_unless_forced(project, tmp_path):
    epub = book(tmp_path)
    import_epub(project, epub, "vol01")
    chapters = project.text_dir / "vol01" / "chapters.toml"
    edited = chapters.read_text(encoding="utf-8").replace("kept = false", "kept = true", 1)
    chapters.write_text(edited, encoding="utf-8")
    with pytest.raises(ImportRefused) as caught:
        import_epub(project, epub, "vol01")
    assert "1 existing file(s)" in str(caught.value)
    assert chapters.read_text(encoding="utf-8") == edited
    import_epub(project, epub, "vol01", force=True)
    assert chapters.read_text(encoding="utf-8") != edited


def test_reimport_refuses_to_overwrite_existing_text(project, tmp_path):
    import_epub(project, book(tmp_path), "vol01")
    changed = book(tmp_path, extra_chapter=" Then dawn.")
    with pytest.raises(ImportRefused):
        import_epub(project, changed, "vol01")
    assert "dawn" not in (project.text_dir / "vol01" / "04.txt").read_text(encoding="utf-8")


def test_refusal_hides_file_names_past_the_boundary(project, tmp_path):
    import_epub(project, book(tmp_path), "vol05")
    (project.text_dir / "vol05" / "03.txt").write_text("Edited.\n", encoding="utf-8")
    with pytest.raises(ImportRefused) as caught:
        import_epub(project, book(tmp_path), "vol05")
    assert "03.txt" not in caught.value.render()
    assert "build/private/" in caught.value.render()


def test_unplaced_entries_are_listed_in_chapters_toml(project, tmp_path):
    epub = build_epub(
        tmp_path / "b.epub",
        [("a.xhtml", page("<p>Uno.</p>"))],
        nav_links=[("a.xhtml", "One"), ("a.xhtml#gone", "Two")],
    )
    import_epub(project, epub, "vol01")
    entries = load_chapters(project, "vol01")
    assert [(e.title, e.kept, e.reason, e.file) for e in entries] == [
        ("One", True, "chapter", "01.txt"),
        ("Two", False, "anchor_not_found", None),
    ]
