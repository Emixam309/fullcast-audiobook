"""The routes of the Requests tab: what the AI asks the owner to hear or decide.

- ``GET /api/requests``: ``{"open": [view...], "done": [summary...], "hidden": {"count",
  "open"}}``. Open requests first, oldest first, each in full (so that a draft saved from
  another page shows at the next poll); answered, closed and unreadable ones after, newest
  first, as summaries; the requests the spoiler rule hides are only counted.
- ``GET /api/requests/<id>``: one request in full; answered, with its answer and the key.
- ``PUT /api/requests/<id>/draft`` ``{"items": {...}, "decision"?}``: the answer being given,
  checked against the request (``RequestStore.save_draft``); saving the same draft again
  changes nothing but its time.
- ``POST /api/requests/<id>/submit``: the final answer (``RequestStore.submit``, serialised
  there); the answer is the request in full, with the key.

**Blind.** Before submission nothing sent tells the variants of a blind item apart: no label,
no file name, no source; their order is the one drawn when the request was made and kept in
``request.json`` (the same on every page and after a reload); each sound has an address of its
own, drawn once and kept for the server's life (``App.kept_media_url``). A blind item whose
sounds are not all of one container (refused at creation, so only a file changed by hand)
says so (``not_blind``) rather than pretend. After submission each variant carries its label.

**Hidden.** The spoiler rule is the store's (``RequestStore.page_view`` / ``is_hidden``): a
request past ``read_up_to``, or of no volume while a boundary is set, is hidden unless the AI
marked it ``anonymous`` in its request file. Nothing the page sends decides it. A hidden
request is only counted; by its id it is "unknown".

**Track names.** A transition request holds track ids only; its view and its summary carry
``track`` (and each item ``tracks``) as ``{"id", "label"}``, the label made at each read by
``music.labels.track_label``: a title the titles rule hides never shows, even in an old request.

**Odd files.** ``request.json`` is read back and every value the page uses is checked for
its type first: one that does not fit makes the request "unreadable" (its id and nothing
else: neither its volume nor its anonymity can be trusted). A draft that no longer fits the
request is no draft; an answer is shown with only what fits.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from pathlib import Path
from typing import Any

from fullcast import spoilers
from fullcast.music.labels import track_label
from fullcast.music.library import load_library
from fullcast.music.paths import MusicError
from fullcast.music.settings import load_settings
from fullcast.project import Project
from fullcast.review.requests import (
    AUDIO_FORMATS,
    DECISIONS,
    SELECTS,
    TRANSITION_CHOICES,
    TRANSITION_ID,
    VARIANT_KINDS,
    Request,
    RequestStore,
    ReviewError,
    check_answer,
    read_json,
)
from fullcast.ui.routing import ApiError, route
from fullcast.ui.routing import Request as HttpRequest

# the refusals of these routes: each has a sentence in the page's string table
ERROR_CODES = ("unknown_request", "not_answerable", "already_answered", "request_closed",
               "bad_draft", "bad_answer", "incomplete_answer")  # fmt: skip
SHOWN_KINDS = ("listen", "choice", "voice", "transition")
ID_PATTERN = r"[0-9]{8}-[0-9]{6}-[0-9]{6}-[0-9a-f]{4}"
_ID = re.compile(ID_PATTERN)
_MEDIA = re.compile(r"[0-9a-f]{12}")
_VOLUME = re.compile(r"vol[0-9]+")
_TRACK = re.compile(r"\bt[0-9]+\b")  # a track id in a transition request's labels and title
Namer = Callable[[str], dict[str, str]]  # a track id -> {"id", "label"}
_BASE_KEYS = ("id", "kind", "title", "volume", "anonymous", "state", "created_at")


# -- reading a request back -----------------------------------------------------------------


def _texts(rows: object, keys: tuple[str, ...]) -> bool:
    return isinstance(rows, list) and all(
        isinstance(row, dict) and all(isinstance(row.get(key), str) for key in keys) for row in rows
    )


def _item_fits(kind: str, item: object) -> bool:
    if not isinstance(item, dict):
        return False
    if not (isinstance(item.get("id"), str) and isinstance(item.get("question"), str)):
        return False
    if item.get("select", "one") not in SELECTS or not _texts(item.get("facts", []),
                                                               ("label", "value")):  # fmt: skip
        return False
    if not _sounds_fit(item.get("variants", [])):  # a choice may have sounds too
        return False
    if kind in VARIANT_KINDS:
        defects = item.get("defects", [])
        if not (isinstance(defects, list) and all(isinstance(d, str) for d in defects)):
            return False
        if kind == "transition":
            return _transition_fits(item)
        return True
    return _texts(item.get("options", []), ("id", "text")) and isinstance(
        item.get("other", False), bool
    )


def _sounds_fit(variants: object) -> bool:
    if not _texts(variants, ("media", "file", "label", "source")):
        return False
    for variant in variants:
        stem, dot, ext = variant["file"].partition(".")
        if not _MEDIA.fullmatch(variant["media"]) or stem != variant["media"]:
            return False
        if not dot or f".{ext}" not in AUDIO_FORMATS:
            return False
    return True


def _transition_fits(item: dict[str, Any]) -> bool:
    transition, splices = item.get("transition"), item.get("splices")
    if not (isinstance(transition, str) and TRANSITION_ID.fullmatch(transition)):
        return False
    return isinstance(splices, list) and all(
        isinstance(s, int | float) and not isinstance(s, bool) for s in splices
    )


def _fits(raw: object, request_id: str, legacy: bool = False) -> bool:
    """Whether every value of ``request.json`` the page uses has its type. A ``legacy``
    request (a transition request stored as given by an older version) is not judged on its
    items: it is shown as not displayable."""
    if not isinstance(raw, dict) or raw.get("id") != request_id:
        return False
    kind = raw.get("kind")
    if not (isinstance(kind, str) and isinstance(raw.get("title"), str)):
        return False
    volume = raw.get("volume")
    if volume is not None and not (isinstance(volume, str) and _VOLUME.fullmatch(volume)):
        return False
    if not all(isinstance(raw.get(key, False), bool) for key in ("anonymous", "blind")):
        return False
    if not isinstance(raw.get("created_at"), str):
        return False
    if raw.get("closed_at") is not None and not isinstance(raw.get("closed_at"), str):
        return False
    if kind not in SHOWN_KINDS or legacy:
        return True
    if kind == "voice" and not isinstance(raw.get("voice"), str):
        return False
    items = raw.get("items")
    return isinstance(items, list) and all(_item_fits(kind, item) for item in items)


def _read(store: RequestStore, request_id: str) -> Request | None:
    """The request, or None when it cannot be read or does not fit."""
    try:
        request = store.load(request_id)
    except (ReviewError, OSError):
        return None
    return request if _fits(request.raw, request_id, request.legacy) else None


def _unreadable_hidden(store: RequestStore, request_id: str) -> bool:
    """Whether a request that cannot be read is to be hidden: its volume past the boundary,
    or not known (fail closed, as a request of no volume is). Its ``anonymous`` cannot be
    trusted, so it never shows it."""
    project = store.project
    if project.read_up_to is None:
        return False
    try:
        raw = read_json(store.folder(request_id) / "request.json")
    except (ReviewError, OSError, ValueError, RecursionError):
        return True
    volume = raw.get("volume") if isinstance(raw, dict) else None
    if not (isinstance(volume, str) and _VOLUME.fullmatch(volume)):
        return True
    return spoilers.is_hidden(project, volume)


def _unreadable(request_id: str) -> dict[str, Any]:
    return {"id": request_id, "state": "unreadable", "displayable": False, "answerable": False}


def _answered(store: RequestStore, request: Request) -> bool:
    return (store.base / request.id / "answer.json").is_file()


# -- what the page receives -------------------------------------------------------------


def _draft(store: RequestStore, request: Request) -> dict[str, Any] | None:
    """The draft as the store would take it now; None when absent or when it no longer fits."""
    try:
        draft = store.draft(request.id)
    except (ReviewError, ValueError, OSError):
        return None
    if not draft:
        return None
    body: dict[str, Any] = {"items": draft.get("items", {})}
    if "decision" in draft:
        body["decision"] = draft["decision"]
    try:
        normal, problems = check_answer(request, body, complete=False)
    except (TypeError, ValueError, AttributeError, RecursionError):
        return None
    if problems:
        return None
    saved = draft.get("saved_at")
    normal["saved_at"] = saved if isinstance(saved, str) and len(saved) <= 64 else None
    return normal


def _answer(store: RequestStore, request: Request) -> dict[str, Any]:
    """What ``answer.json`` holds that fits the request: never its key nor its sources (the
    labels are given beside the variants)."""
    try:
        data = store.answer(request.id)
    except (ReviewError, ValueError, OSError):
        data = None
    if not isinstance(data, dict) or not isinstance(data.get("items"), dict):
        return {"readable": False}
    out: dict[str, Any] = {"readable": True, "items": {}}
    submitted = data.get("submitted_at")
    out["submitted_at"] = submitted if isinstance(submitted, str) and len(submitted) <= 64 else None
    decision = data.get("decision")
    if isinstance(decision, str) and decision in DECISIONS:
        out["decision"] = decision
    for item in request.items:
        entry = data["items"].get(item.id)
        if not isinstance(entry, dict):
            continue
        if request.kind == "transition":  # keep or refuse, its label as it stands
            allowed = list(TRANSITION_CHOICES)
        elif request.kind in VARIANT_KINDS:
            allowed = [v.media for v in item.variants]
        else:
            allowed = [o.id for o in item.options]
        sounds = [v.media for v in item.variants]
        chosen = entry.get("chosen")
        shown: dict[str, Any] = {
            "skipped": entry.get("skipped") is True,
            "chosen": [c for c in chosen if isinstance(c, str) and c in allowed]
            if isinstance(chosen, list)
            else [],
        }
        other = entry.get("other")
        if item.other and isinstance(other, str):
            shown["other"] = other
        defects = entry.get("defects")
        if request.kind in VARIANT_KINDS and item.has_variants:
            shown["defects"] = {
                media: [d for d in labels if isinstance(d, str) and d in item.defects]
                for media, labels in (defects.items() if isinstance(defects, dict) else ())
                if media in sounds and isinstance(labels, list)
            }
        remark = entry.get("remark")
        shown["remark"] = remark if isinstance(remark, str) else ""
        out["items"][item.id] = shown
    return out


def _namer(project: Project) -> Namer:
    """``id -> {"id", "label"}``: the label as ``track_label`` gives it now (the titles rule
    of ``music/music.toml``); the id alone when the catalogue or the settings cannot be read
    or the track is not in it. Never stored: a request file holds ids only."""
    try:
        library, settings = load_library(project), load_settings(project)
    except (MusicError, OSError):
        return lambda track_id: {"id": track_id, "label": track_id}

    def name(track_id: str) -> dict[str, str]:
        try:
            label = track_label(project, settings, library.get(track_id))
        except MusicError:
            label = track_id
        return {"id": track_id, "label": label}

    return name


def _track_ids(text: str) -> list[str]:
    return _TRACK.findall(text)


def _name_tracks(view: dict[str, Any], request: Request,
                 name: Namer) -> None:  # fmt: skip
    """A transition request's tracks by their labels: ``track`` (its own, from its first item,
    else from its title) and each item's ``tracks`` (two for a crossing)."""
    first: list[str] = []
    for shown in view.get("items", []):
        variants = shown.get("variants") or [{}]
        ids = _track_ids(variants[0].get("label", "")) if not request.blind else []
        shown["tracks"] = [name(track_id) for track_id in ids]
        first = first or ids
    ids = first or _track_ids(request.title)
    view["track"] = name(ids[0]) if ids else None


def _waits(store: RequestStore, request: Request) -> bool:
    """Whether the owner can answer the request now (``answerable``)."""
    displayable = request.kind in SHOWN_KINDS and not request.legacy
    return displayable and store.state(request) == "open" and not _answered(store, request)


def count_waiting(project: Project) -> dict[str, int]:
    """What waits for the owner, of what the page may show, in one read of the store:
    ``answerable`` requests, and the ``transitions`` among them to hear (a request holds
    several). Given by the overview: the left column says them whatever the view."""
    store = RequestStore(project)
    answerable = transitions = 0
    for request_id in store.ids():
        request = _read(store, request_id)
        if request is None or store.is_hidden(request) or not _waits(store, request):
            continue
        answerable += 1
        if request.kind == "transition":
            transitions += len(request.items)
    return {"answerable": answerable, "transitions": transitions}


def _view(http: HttpRequest, store: RequestStore, request: Request,
          name: Namer | None = None) -> dict[str, Any] | None:  # fmt: skip
    """The request in full as the page may see it; None when the spoiler rule hides it."""
    view = store.view_of(request)  # the store's rule: None when hidden; one read
    if view is None:
        return None
    displayable = request.kind in SHOWN_KINDS and not request.legacy
    if not displayable:
        out = {key: view[key] for key in _BASE_KEYS}
        return {**out, "displayable": False, "answerable": False}
    if request.kind == "transition":
        _name_tracks(view, request, name or _namer(http.project))
    answered = _answered(store, request)
    view["displayable"] = True
    view["answerable"] = _waits(store, request)
    view["draft"] = _draft(store, request) if view["answerable"] else None
    for shown, item in zip(view["items"], request.items, strict=True):
        if not item.has_variants:
            continue
        formats = {Path(v.file).suffix.lower() for v in item.variants}
        if request.blind and len(formats) > 1:
            shown["not_blind"] = True
        for shown_variant, variant in zip(shown["variants"], item.variants, strict=True):
            shown_variant["url"] = http.app.kept_media_url(
                ("request", request.id, variant.media),
                store.base / request.id / "media" / variant.file,
                volume=request.volume,
                blind=request.blind,
                anonymous=request.anonymous,  # the AI's request says it, never the page
            )
            if answered:
                shown_variant["label"] = variant.label  # the key, once answered
    if answered:
        view["answer"] = _answer(store, request)
    return view


def _summary(store: RequestStore, request: Request,
             name: Namer) -> dict[str, Any]:  # fmt: skip
    out = {
        "id": request.id,
        "kind": request.kind,
        "title": request.title,
        "volume": request.volume,
        "state": "answered" if _answered(store, request) else store.state(request),
        "created_at": request.created_at,
        "displayable": request.kind in SHOWN_KINDS and not request.legacy,
        "answerable": False,
    }
    if request.kind == "transition":
        ids = _track_ids(request.title)
        out["track"] = name(ids[0]) if ids else None
    return out


# -- the routes ---------------------------------------------------------------------------


def _store(http: HttpRequest) -> RequestStore:
    return RequestStore(http.project)


def _find(http: HttpRequest) -> tuple[RequestStore, str, Request | None]:
    """The store, the id and the request (None: unreadable); 404 for an unknown or a hidden
    one, whatever the page sends."""
    request_id = http.params["request_id"]
    if not _ID.fullmatch(request_id):
        raise ApiError(404, "unknown_request")
    store = _store(http)
    try:
        store.folder(request_id)
    except ReviewError:
        raise ApiError(404, "unknown_request") from None
    request = _read(store, request_id)
    if request is not None and store.is_hidden(request):
        raise ApiError(404, "unknown_request")
    if request is None and _unreadable_hidden(store, request_id):
        raise ApiError(404, "unknown_request")
    return store, request_id, request


# kinds this tab answers itself: a voice request is answered by the Voices tab's approval or
# refusal (voices_api.answer_requests), never by a decision sent here, which would approve
# nothing in cast.json
ANSWERED_HERE = ("listen", "choice", "transition")


def _answerable(http: HttpRequest) -> tuple[RequestStore, Request]:
    store, _, request = _find(http)
    if request is None or request.kind not in ANSWERED_HERE or request.legacy:
        raise ApiError(409, "not_answerable")
    _refuse_unless_open(store, request)
    return store, request


def _refuse_unless_open(store: RequestStore, request: Request) -> None:
    if _answered(store, request):
        raise ApiError(409, "already_answered")
    fresh = _read(store, request.id)
    if fresh is not None and store.state(fresh) == "closed":
        raise ApiError(409, "request_closed")


@route("GET", "/api/requests")
def get_requests(http: HttpRequest) -> dict[str, Any]:
    store = _store(http)
    name = _namer(http.project)  # the catalogue and the titles rule read once per listing
    shown: list[dict[str, Any]] = []
    done: list[dict[str, Any]] = []
    hidden = hidden_open = 0
    for request_id in store.ids():
        request = _read(store, request_id)
        if request is None:
            if _unreadable_hidden(store, request_id):
                hidden += 1  # its state cannot be told: counted, never as open
            else:
                done.append(_unreadable(request_id))
            continue
        if store.is_hidden(request):
            hidden += 1
            hidden_open += store.state(request) == "open" and not _answered(store, request)
            continue
        if store.state(request) == "open" and not _answered(store, request):
            view = _view(http, store, request, name)
            if view is not None:
                shown.append(view)
        else:
            done.append(_summary(store, request, name))
    done.reverse()  # newest first
    return {"open": shown, "done": done, "hidden": {"count": hidden, "open": hidden_open}}


@route("GET", "/api/requests/<request_id>")
def get_request(http: HttpRequest) -> dict[str, Any]:
    store, request_id, request = _find(http)
    if request is None:
        return _unreadable(request_id)
    view = _view(http, store, request)
    if view is None:  # hidden: already refused by _find
        raise ApiError(404, "unknown_request")
    return view


@route("PUT", "/api/requests/<request_id>/draft")
def put_draft(http: HttpRequest) -> dict[str, Any]:
    store, request = _answerable(http)
    try:
        store.save_draft(request.id, http.body)
    except ReviewError:
        _refuse_unless_open(store, request)  # answered or closed meanwhile
        raise ApiError(400, "bad_draft") from None
    except (TypeError, ValueError, AttributeError, RecursionError):
        raise ApiError(400, "bad_draft") from None
    return {"draft": _draft(store, request)}


@route("POST", "/api/requests/<request_id>/submit")
def post_submit(http: HttpRequest) -> dict[str, Any]:
    store, request = _answerable(http)
    try:
        store.submit(request.id, http.body)
    except ReviewError as error:
        _refuse_unless_open(store, request)  # answered or closed meanwhile
        if error.incomplete:  # only a choice or a decision is missing
            raise ApiError(400, "incomplete_answer") from None
        raise ApiError(400, "bad_answer") from None
    except (TypeError, ValueError, AttributeError, RecursionError):
        raise ApiError(400, "bad_answer") from None
    view = _view(http, store, request)
    if view is None:
        raise ApiError(404, "unknown_request")
    return view
