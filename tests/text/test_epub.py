import zipfile

import pytest

from epub_builder import build_epub, page
from fullcast.text.epub import EpubError, read_epub


def sections(book):
    return [(s.title, s.paragraphs) for s in book.sections]


def test_spine_order_and_nav_titles(tmp_path):
    epub = build_epub(
        tmp_path / "b.epub",
        [
            ("cover.xhtml", page("<p>Cover art</p>")),
            ("c2.xhtml", page("<h1>Two</h1><p>Second.</p>")),
            ("c1.xhtml", page("<h1>One</h1><p>First.</p>")),
        ],
        nav_links=[("c2.xhtml", "Chapter Two"), ("c1.xhtml", "Chapter One")],
    )
    book = read_epub(epub)
    assert book.title == "Invented Book" and book.language == "en"
    assert sections(book) == [
        (None, ["Cover art"]),
        ("Chapter Two", ["Two", "Second."]),
        ("Chapter One", ["One", "First."]),
    ]
    assert [s.in_toc for s in book.sections] == [False, True, True]


def test_ncx_titles_when_there_is_no_nav(tmp_path):
    epub = build_epub(
        tmp_path / "b.epub",
        [("a.xhtml", page("<p>Alpha.</p>")), ("b.xhtml", page("<p>Beta.</p>"))],
        ncx_links=[("a.xhtml", "First Part"), ("b.xhtml", "Second Part")],
    )
    assert sections(read_epub(epub)) == [("First Part", ["Alpha."]), ("Second Part", ["Beta."])]


def test_several_chapters_in_one_file_and_one_chapter_over_several_files(tmp_path):
    body = '<h2 id="c1">One</h2><p>Uno.</p><h2 id="c2">Two</h2><p>Dos.</p>'
    epub = build_epub(
        tmp_path / "b.epub",
        [("both.xhtml", page(body)), ("more.xhtml", page("<p>Still two.</p>"))],
        nav_links=[("both.xhtml#c1", "One"), ("both.xhtml#c2", "Two")],
    )
    assert sections(read_epub(epub)) == [  # no empty section before "One"
        ("One", ["One", "Uno."]),
        ("Two", ["Two", "Dos.", "Still two."]),
    ]


def test_no_table_of_contents_gives_one_section_per_file(tmp_path):
    epub = build_epub(
        tmp_path / "b.epub",
        [("a.xhtml", page("<h1>Opening</h1><p>Text.</p>")), ("b.xhtml", page("<p>More.</p>"))],
        metadata="",
    )
    book = read_epub(epub)
    assert (book.title, book.author, book.language) == (None, None, None)
    assert sections(book) == [("Opening", ["Opening", "Text."]), (None, ["More."])]


def test_inline_cleanup_ruby_notes_images_drop_caps_spaces(tmp_path):
    body = (
        "<p><span class='dropcap'>O</span><span>nce</span> upon a time.</p>"
        "<p>The <ruby>城<rt>しろ</rt></ruby> stood<a epub:type='noteref' href='#n1'>1</a> "
        "high<sup><a href='#n2'>2</a></sup> on the 1<sup>st</sup> hill.</p>"
        "<p>Soft­hy­phen, no break,​ and <img src='x.png' alt='pic'/>image.</p>"
        "<p>Line<br/>break &amp; entity&nbsp;here.</p>"
        "<aside epub:type='footnote' id='n1'><p>A note.</p></aside>"
    )
    epub = build_epub(tmp_path / "b.epub", [("a.xhtml", page(body))], nav_links=[("a.xhtml", "A")])
    assert read_epub(epub).sections[0].paragraphs == [
        "Once upon a time.",
        "The 城 stood high on the 1st hill.",
        "Softhyphen, no break, and image.",
        "Line break & entity here.",
    ]


def test_scene_breaks_become_three_stars(tmp_path):
    body = "<p>Before.</p><p>* * *</p><p>After.</p><hr/><p>◇◇◇</p><p>End.</p><p>***</p>"
    epub = build_epub(tmp_path / "b.epub", [("a.xhtml", page(body))], nav_links=[("a.xhtml", "A")])
    assert read_epub(epub).sections[0].paragraphs == ["Before.", "***", "After.", "***", "End."]


def test_nav_page_in_spine_and_non_linear_items_stand_alone(tmp_path):
    epub = build_epub(
        tmp_path / "b.epub",
        [("a.xhtml", page("<p>Story.</p>")), ("notes.xhtml", page("<p>Notes.</p>"))],
        nav_links=[("a.xhtml", "A")],
        nav_in_spine=True,
        non_linear=("notes.xhtml",),
    )
    book = read_epub(epub)
    assert [(s.title, s.linear, s.nav) for s in book.sections] == [
        ("A", True, False),
        (None, False, False),
        ("Contents", True, True),
    ]


def test_percent_encoded_hrefs_and_relative_folders(tmp_path):
    epub = build_epub(
        tmp_path / "b.epub",
        [("my%20page.xhtml", page("<p>Spaced.</p>"))],
        nav_links=[("my%20page.xhtml", "Spaced")],
        folder="content/text",
    )
    # the manifest href is percent-encoded; the member name has a space
    with zipfile.ZipFile(epub) as archive:
        names = archive.namelist()
    assert "content/text/my%20page.xhtml" in names
    rebuilt = tmp_path / "c.epub"
    with zipfile.ZipFile(epub) as old, zipfile.ZipFile(rebuilt, "w") as new:
        for name in names:
            new.writestr(name.replace("%20", " "), old.read(name))
    assert sections(read_epub(rebuilt)) == [("Spaced", ["Spaced."])]


def test_not_a_zip_is_refused(tmp_path):
    bad = tmp_path / "bad.epub"
    bad.write_text("not a zip")
    with pytest.raises(EpubError):
        read_epub(bad)


def test_archive_paths_are_never_extracted(tmp_path, monkeypatch):
    def refuse(*args, **kwargs):
        raise AssertionError("extract called")

    monkeypatch.setattr(zipfile.ZipFile, "extract", refuse)
    monkeypatch.setattr(zipfile.ZipFile, "extractall", refuse)
    epub = build_epub(tmp_path / "b.epub", [("../../evil.xhtml", page("<p>Hi.</p>"))], nav_links=[])
    read_epub(epub)
    assert sorted(p.name for p in tmp_path.iterdir()) == ["b.epub"]


def test_an_id_on_a_self_closing_tag_is_an_anchor(tmp_path):
    body = '<p>Uno.</p><span id="c2"/><p>Dos.</p>'
    epub = build_epub(
        tmp_path / "b.epub",
        [("a.xhtml", page(body))],
        nav_links=[("a.xhtml", "One"), ("a.xhtml#c2", "Two")],
    )
    assert sections(read_epub(epub)) == [("One", ["Uno."]), ("Two", ["Dos."])]


def test_entries_that_cannot_be_placed_are_kept_with_a_reason(tmp_path):
    epub = build_epub(
        tmp_path / "b.epub",
        [("a.xhtml", page("<p>Uno.</p><p>Dos.</p>")), ("b.xhtml", page("<p>Tres.</p>"))],
        nav_links=[
            ("a.xhtml", "One"),
            ("a.xhtml#gone", "Two"),
            ("b.xhtml", "Three"),
            ("missing.xhtml", "Four"),
        ],
    )
    book = read_epub(epub)
    assert [(s.title, s.paragraphs, s.missing) for s in book.sections] == [
        ("One", ["Uno.", "Dos."], None),
        ("Two", [], "anchor_not_found"),
        ("Three", ["Tres."], None),
        ("Four", [], "file_not_in_spine"),
    ]


def test_ordinary_numbers_in_links_are_kept(tmp_path):
    body = (
        '<p>See page <a href="#p2">2</a> and note<a href="#n1">1</a>.</p>'
        '<p>Squared x<sup>2</sup>.</p><aside epub:type="footnote" id="n1"><p>N.</p></aside>'
    )
    epub = build_epub(tmp_path / "b.epub", [("a.xhtml", page(body))], nav_links=[("a.xhtml", "A")])
    assert read_epub(epub).sections[0].paragraphs == ["See page 2 and note.", "Squared x2."]


def test_a_member_repeated_in_the_spine_is_read_once(tmp_path):
    epub = build_epub(
        tmp_path / "b.epub",
        [("a.xhtml", page("<p>Once.</p>")), ("a.xhtml", page("<p>Once.</p>"))],
        nav_links=[("a.xhtml", "A")],
    )
    assert sections(read_epub(epub)) == [("A", ["Once."])]


def test_the_total_size_read_is_bounded(tmp_path, monkeypatch):
    from fullcast.text import epub as module

    monkeypatch.setattr(module, "MAX_TOTAL_BYTES", 2000)
    pages = [(f"p{n}.xhtml", page("<p>" + "word " * 100 + "</p>")) for n in range(5)]
    with pytest.raises(EpubError):
        read_epub(build_epub(tmp_path / "b.epub", pages, nav_links=[("p0.xhtml", "A")]))


def test_two_entries_at_one_place_and_entries_in_non_linear_files_are_accounted(tmp_path):
    epub = build_epub(
        tmp_path / "b.epub",
        [
            ("a.xhtml", page('<p>Uno.</p><h2 id="x">Two</h2><p>Dos.</p>')),
            ("extra.xhtml", page('<p>Bonus.</p><p id="y">More.</p>')),
        ],
        nav_links=[
            ("a.xhtml", "Part"),
            ("a.xhtml", "One"),
            ("a.xhtml#x", "Two A"),
            ("a.xhtml#x", "Two B"),
            ("extra.xhtml", "Extra"),
            ("extra.xhtml#y", "Extra More"),
        ],
        non_linear=("extra.xhtml",),
    )
    book = read_epub(epub)
    found = [(s.title, s.missing) for s in book.sections if s.toc_entry]
    assert found == [
        ("Part", "same_place_as"),
        ("One", None),
        ("Two A", "same_place_as"),
        ("Two B", None),
        ("Extra", None),
        ("Extra More", "not_linear"),
    ]


def test_every_table_of_contents_entry_is_accounted_for(tmp_path):
    links = [
        ("a.xhtml", "A"),
        ("a.xhtml", ""),
        ("a.xhtml#gone", "Gone"),
        ("a.xhtml#m", "M1"),
        ("a.xhtml#m", "M2"),
        ("nowhere.xhtml", "Nowhere"),
        ("n.xhtml", "N"),
        ("n.xhtml#k", "NK"),
        ("b.xhtml", "B"),
    ]
    epub = build_epub(
        tmp_path / "b.epub",
        [
            ("a.xhtml", page('<p>One.</p><span id="m"/><p>Two.</p>')),
            ("n.xhtml", page('<p id="k">Note.</p>')),
            ("b.xhtml", page("<p>Three.</p>")),
        ],
        nav_links=links,
        non_linear=("n.xhtml",),
    )
    assert sum(s.toc_entry for s in read_epub(epub).sections) == len(links)


def test_anchor_or_heading_inside_a_link_keeps_text_in_place(tmp_path):
    body = (
        '<p>Before <a href="x.xhtml">link <span id="c2"/>after</a> end.</p>'
        '<a href="y.xhtml"><h3>Linked heading</h3></a><p>Body.</p><p>More.</p>'
    )
    epub = build_epub(
        tmp_path / "b.epub",
        [("a.xhtml", page(body))],
        nav_links=[("a.xhtml", "One"), ("a.xhtml#c2", "Two")],
    )
    book = read_epub(epub)
    assert book.sections[0].paragraphs == ["Before link"]
    assert book.sections[1].paragraphs == ["after end.", "Linked heading", "Body.", "More."]
    assert book.sections[1].headings == 0  # the heading is not the section's first paragraph


def test_data_id_is_not_an_id():
    from fullcast.text.epub_html import note_ids

    html = '<aside epub:type="footnote" data-id="d1" id="n1">x</aside>'
    assert note_ids(html) == {"n1"}
