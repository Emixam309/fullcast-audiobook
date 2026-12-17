"""Build tiny EPUB files in memory for tests (invented content only)."""

from __future__ import annotations

import zipfile
from pathlib import Path

CONTAINER = """<?xml version="1.0"?>
<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">
  <rootfiles><rootfile full-path="{opf}" media-type="application/oebps-package+xml"/></rootfiles>
</container>"""


def page(body: str, title: str = "x") -> str:
    return (
        '<?xml version="1.0" encoding="utf-8"?>\n<html xmlns="http://www.w3.org/1999/xhtml" '
        'xmlns:epub="http://www.idpf.org/2007/ops"><head><title>'
        f"{title}</title></head><body>{body}</body></html>"
    )


def nav(links: list[tuple[str, str]], typed: bool = True) -> str:
    items = "".join(f'<li><a href="{href}">{label}</a></li>' for href, label in links)
    kind = ' epub:type="toc"' if typed else ""
    return page(f"<nav{kind}><h1>Contents</h1><ol>{items}</ol></nav>")


def ncx(links: list[tuple[str, str]]) -> str:
    points = "".join(
        f'<navPoint id="p{n}"><navLabel><text>{label}</text></navLabel>'
        f'<content src="{href}"/></navPoint>'
        for n, (href, label) in enumerate(links)
    )
    return (
        '<?xml version="1.0"?><ncx xmlns="http://www.daisy.org/z3986/2005/ncx/" version="2005-1">'
        f"<navMap>{points}</navMap></ncx>"
    )


def build_epub(
    path: Path,
    pages: list[tuple[str, str]],
    *,
    nav_links: list[tuple[str, str]] | None = None,
    ncx_links: list[tuple[str, str]] | None = None,
    metadata: str = "<dc:title>Invented Book</dc:title><dc:language>en</dc:language>",
    nav_in_spine: bool = False,
    non_linear: tuple[str, ...] = (),
    folder: str = "OEBPS",
) -> Path:
    """``pages``: (file name, xhtml) in spine order, stored under ``folder``."""
    manifest = []
    spine = []
    files: dict[str, str] = {}
    for n, (name, xhtml) in enumerate(pages):
        manifest.append(f'<item id="i{n}" href="{name}" media-type="application/xhtml+xml"/>')
        linear = ' linear="no"' if name in non_linear else ""
        spine.append(f'<itemref idref="i{n}"{linear}/>')
        files[f"{folder}/{name}"] = xhtml
    toc_attr = ""
    if nav_links is not None:
        manifest.append(
            '<item id="nav" href="nav.xhtml" media-type="application/xhtml+xml" properties="nav"/>'
        )
        files[f"{folder}/nav.xhtml"] = nav(nav_links)
        if nav_in_spine:
            spine.append('<itemref idref="nav"/>')
    if ncx_links is not None:
        manifest.append('<item id="ncx" href="toc.ncx" media-type="application/x-dtbncx+xml"/>')
        files[f"{folder}/toc.ncx"] = ncx(ncx_links)
        toc_attr = ' toc="ncx"'
    opf = (
        '<?xml version="1.0"?><package xmlns="http://www.idpf.org/2007/opf" version="3.0">'
        f'<metadata xmlns:dc="http://purl.org/dc/elements/1.1/">{metadata}</metadata>'
        f"<manifest>{''.join(manifest)}</manifest><spine{toc_attr}>{''.join(spine)}</spine>"
        "</package>"
    )
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("mimetype", "application/epub+zip")
        archive.writestr("META-INF/container.xml", CONTAINER.format(opf=f"{folder}/content.opf"))
        archive.writestr(f"{folder}/content.opf", opf)
        for name, text in files.items():
            archive.writestr(name, text)
    return path
