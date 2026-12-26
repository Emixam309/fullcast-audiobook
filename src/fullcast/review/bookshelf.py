"""The bookmarks of an Audiobookshelf server, made remarks on the takes heard at their instants.

``read_bookmarks`` asks the server for the bookmarks of the token's user, finds which volume of
the project each one's item is (one of its files has the name of the copy ``produce`` puts in
the library, ``m4b.library_path``, the file name alone, case ignored) and which take is heard
there (``assembly.book_time``). It writes nothing; ``RemarkLog.add_bookmarks`` does.

**The server** is only read: GET requests, to the address of ``[audiobookshelf] url`` alone (no
redirection followed, no proxy).

**The token** comes from the environment (``TOKEN_VARIABLE``) and goes in the ``Authorization``
header of those requests, nowhere else: no message of this module repeats it, nor the address,
nor what the server or ``urllib`` say of a request.
"""

from __future__ import annotations

import json
import math
import os
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from http.client import HTTPException
from pathlib import PurePosixPath
from typing import Any
from urllib.error import HTTPError
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

from fullcast.assembly import m4b
from fullcast.assembly.book_time import Book, BookTimeError, Place, clock, doubts, read_book
from fullcast.project import Project
from fullcast.review.remarks import Bookmark, one_line
from fullcast.review.requests import MAX_TEXT
from fullcast.spoilers import FullcastError

TOKEN_VARIABLE = "AUDIOBOOKSHELF_TOKEN"
TIMEOUT = 20  # seconds without an answer

_ITEM_ID = re.compile(r"[A-Za-z0-9_-]{1,64}")


class BookshelfError(FullcastError):
    """The bookmarks cannot be read. Its text names neither the token nor the address."""


@dataclass(frozen=True)
class Found:
    """A bookmark, the take heard at its instant and the remark it makes."""

    bookmark: Bookmark
    place: Place
    title: str  # on one line; may be empty
    doubts: list[str]  # why the take may not be the one heard (``remarks.DOUBTS``)

    @property
    def text(self) -> str:
        return f"[{clock(self.bookmark.time)}] {self.title}".strip()[:MAX_TEXT]


@dataclass
class Reading:
    """What the server's bookmarks are for this project; every number counts bookmarks."""

    total: int = 0
    known: int = 0  # already made remarks
    others: int = 0  # of other books
    gone: int = 0  # of items the server no longer gives
    unclear: int = 0  # of an item that holds several volumes
    unreadable: int = 0
    found: list[Found] = field(default_factory=list)  # by volume, then by instant
    past_the_end: dict[str, int] = field(default_factory=dict)  # by volume
    unplaced: dict[str, int] = field(default_factory=dict)  # a volume not assembled
    books: dict[str, Book] = field(default_factory=dict)  # those the found ones were placed in


# -- the server -------------------------------------------------------------------------------


class _NoRedirect(HTTPRedirectHandler):
    """A redirection is an answer like another: followed, it would be given the token too."""

    def redirect_request(self, *args: Any, **kwargs: Any) -> None:
        return None


class _Refused(Exception):
    """The server answered with an error; ``status``: its HTTP code."""

    def __init__(self, status: int) -> None:
        super().__init__(status)
        self.status = status


def _token() -> str:
    token = os.environ.get(TOKEN_VARIABLE, "").strip()
    if not token:
        raise BookshelfError(
            f"no token: set the environment variable {TOKEN_VARIABLE} to an API key of your "
            "Audiobookshelf user, then run this from a new terminal (never write it in "
            "project.toml)"
        )
    if not re.fullmatch(r"[!-~]+", token):  # http.client would repeat it in its own refusal
        raise BookshelfError(
            f"{TOKEN_VARIABLE} does not hold a token alone (a space or another character that no "
            "token has)"
        )
    return token


class _Server:
    def __init__(self, url: str, token: str) -> None:
        self._url = url
        self._token = token
        self._opener = build_opener(ProxyHandler({}), _NoRedirect())

    def get(self, path: str) -> Any:
        """The JSON at ``path``; ``_Refused`` on an HTTP error, ``BookshelfError`` when there is
        no answer or it is no JSON."""
        request = Request(self._url + path, headers={"Accept": "application/json"}, method="GET")
        request.add_unredirected_header("Authorization", f"Bearer {self._token}")
        try:
            with self._opener.open(request, timeout=TIMEOUT) as answer:
                body = answer.read()
        except HTTPError as error:
            status = error.code
            error.close()
            raise _Refused(status) from None
        except (OSError, HTTPException, ValueError):
            raise BookshelfError(
                "the Audiobookshelf server does not answer: check that it runs, that this machine "
                "reaches it, and [audiobookshelf] url in project.toml"
            ) from None
        try:
            return json.loads(body)
        except ValueError:
            raise _not_audiobookshelf() from None


def _not_audiobookshelf() -> BookshelfError:
    return BookshelfError(
        "what answers at [audiobookshelf] url in project.toml is not Audiobookshelf's API: check "
        "the address, and the path after the host if there is one"
    )


def _failure(status: int) -> BookshelfError:
    if status in (401, 403):
        return BookshelfError(
            f"the Audiobookshelf server refuses the token of {TOKEN_VARIABLE} (HTTP {{status}}): "
            "make a new API key there and set the variable again",
            status=status,
        )
    if 300 <= status < 400:
        return BookshelfError(
            "the Audiobookshelf server sends to another address (HTTP {status}), which is not "
            "followed, for it would be given the token: write the final address in "
            "[audiobookshelf] url in project.toml (https rather than http, perhaps)",
            status=status,
        )
    if status == 404:
        return _not_audiobookshelf()
    return BookshelfError(
        "the Audiobookshelf server answers with an error (HTTP {status})", status=status
    )


def _table(value: object) -> Mapping[str, Any]:
    return value if isinstance(value, dict) else {}


def _rows(value: object) -> list[Mapping[str, Any]]:
    return [_table(row) for row in value] if isinstance(value, list) else []


def _bookmark(row: Mapping[str, Any]) -> Bookmark | None:
    item, time, made = row.get("libraryItemId"), row.get("time"), row.get("createdAt")
    if not isinstance(item, str) or not _ITEM_ID.fullmatch(item):
        return None
    if type(time) not in (int, float) or not math.isfinite(time) or time < 0:
        return None
    return Bookmark(item, time, made if type(made) in (int, float) else None)


def _file_names(item: object) -> set[str]:
    """The names of the files of a library item, case folded."""
    item = _table(item)
    rows = _rows(_table(item.get("media")).get("audioFiles")) + _rows(item.get("libraryFiles"))
    names = (_table(row.get("metadata")).get("filename") for row in rows)
    return {name.casefold() for name in names if isinstance(name, str)}


# -- the project ------------------------------------------------------------------------------


def _volume_names(project: Project) -> dict[str, str]:
    """The volume whose library copy has each file name (case folded)."""
    if project.output_dir is None:
        raise BookshelfError(
            "no output_dir in project.toml: a book of the library is recognized by the file name "
            "of the copy put there"
        )
    names: dict[str, str] = {}
    for volume in project.volumes():
        name = m4b.library_path(project, volume).name.casefold()
        if name in names:
            raise BookshelfError(
                "{first} and {second} have the same file name in the library, so a bookmark "
                "cannot tell which it is in: put {{number}} or {{vol}} in the file name of "
                "output_name in project.toml, not only in its folder",
                first=PurePosixPath(names[name]), second=PurePosixPath(volume),
            )  # fmt: skip
        names[name] = volume
    return names


def _count(counts: dict[str, int], volume: str) -> None:
    counts[volume] = counts.get(volume, 0) + 1


def read_bookmarks(project: Project, known: Iterable[Bookmark] = ()) -> Reading:
    """The bookmarks of the server, each counted or placed on a take; ``known``: those already
    made remarks. ``BookshelfError`` when they cannot be read."""
    if project.audiobookshelf_url is None:
        raise BookshelfError(
            "no Audiobookshelf server: write its address in project.toml, url under "
            "[audiobookshelf]"
        )
    volumes = _volume_names(project)
    server = _Server(project.audiobookshelf_url, _token())
    try:
        answer = server.get("/api/me/bookmarks")
    except _Refused as refusal:
        raise _failure(refusal.status) from None
    if not isinstance(_table(answer).get("bookmarks"), list):
        raise _not_audiobookshelf()

    reading = Reading()
    seen = set(known)
    by_item: dict[str, list[tuple[Bookmark, str]]] = {}
    for row in _rows(answer["bookmarks"]):
        reading.total += 1
        bookmark = _bookmark(row)
        if bookmark is None:
            reading.unreadable += 1
        elif bookmark in seen:
            reading.known += 1
        else:
            seen.add(bookmark)
            title = row.get("title")
            title = one_line(title) if isinstance(title, str) else ""
            by_item.setdefault(bookmark.item, []).append((bookmark, title))

    by_volume: dict[str, list[tuple[Bookmark, str]]] = {}
    for item, marks in by_item.items():
        try:
            names = _file_names(server.get(f"/api/items/{item}?expanded=1"))
        except _Refused as refusal:
            if refusal.status not in (403, 404):
                raise _failure(refusal.status) from None
            reading.gone += len(marks)
            continue
        held = {volumes[name] for name in names if name in volumes}
        if not held:
            reading.others += len(marks)
        elif len(held) > 1:
            reading.unclear += len(marks)
        else:
            by_volume.setdefault(held.pop(), []).extend(marks)

    for volume in (v for v in project.volumes() if v in by_volume):
        marks = sorted(by_volume[volume], key=lambda mark: mark[0].time)
        try:
            book = read_book(project, volume)
        except FullcastError:
            reading.unplaced[volume] = len(marks)
            continue
        for bookmark, title in marks:
            try:
                place = book.at(bookmark.time)
            except BookTimeError:
                _count(reading.past_the_end, volume)
                continue
            reading.books[volume] = book
            unsure = doubts(book, place, bookmark.created_at)
            reading.found.append(Found(bookmark, place, title, unsure))
    return reading
