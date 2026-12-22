"""Requests: what the AI asks the owner to hear or decide, and the answers given in the page.

A request is a folder ``review/requests/<id>/``:

- ``request.json`` and ``media/``: written once by ``fullcast request new`` (the AI's side);
  ``fullcast request close`` adds the closing date;
- ``draft.json`` and ``answer.json``: written by the page's server (the owner's side).

The page receives ``RequestStore.page_view(id)``: sounds under opaque names drawn at creation,
never a source file name; for a blind request no label either, in an order drawn at creation.
The key (which opaque name is which label) joins the answer only when it is submitted.

Spoiler rule (as ``events.py``): a request on a volume past ``read_up_to``, or on no volume
while a boundary is set, is hidden from the page unless the AI marked it ``anonymous``.
"""

from __future__ import annotations

import json
import os
import re
import secrets
import shutil
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Any

from fullcast import spoilers
from fullcast.project import Project
from fullcast.spoilers import FullcastError, atomic_write_text, public_path

REVIEW_DIR = PurePosixPath("review")
REQUESTS_DIR = REVIEW_DIR / "requests"
FORMAT = 1

KINDS = ("listen", "choice", "voice", "transition")
VARIANT_KINDS = ("listen", "voice", "transition")
SELECTS = ("one", "several", "none")
DECISIONS = ("approved", "refused")
# Extension -> what the first bytes of the file must show.
AUDIO_FORMATS = (".wav", ".flac", ".mp3", ".m4a")
MAX_TEXT = 10_000
MAX_TITLE = 500

ID_RE = re.compile(r"\d{8}-\d{6}-\d{6}-[0-9a-f]{4}")
_ID_TIME = "%Y%m%d-%H%M%S-%f"
_NAME_RE = re.compile(r"[A-Za-z0-9_.-]{1,64}")
_VOLUME_RE = re.compile(r"vol\d+")
_MEDIA_RE = re.compile(r"[0-9a-f]{12}")
# A transition request: the registry entry each item asks about, and the owner's two answers.
TRANSITION_ID = re.compile(r"x[0-9]{5}")
TRANSITION_CHOICES = ("keep", "refuse")

_SPEC_KEYS = ("kind", "title", "volume", "anonymous", "blind", "voice", "items")
_ITEM_KEYS = ("id", "question", "select", "facts", "variants", "defects", "options", "other",
              "transition", "splices")  # fmt: skip
_ANSWER_KEYS = ("items", "decision")
_ENTRY_KEYS = ("skipped", "chosen", "other", "defects", "remark")

# ``incomplete``: the answer lacks a choice or a decision (the page says "answer every
# point"); ``invalid``: anything else, a malformed request or answer.
PROBLEM_CODES = ("invalid", "incomplete")


class Problem(str):
    """One problem: its text, unchanged (it compares, joins and dumps to JSON as that text),
    with its ``code``, one of ``PROBLEM_CODES``."""

    code: str

    def __new__(cls, text: str, code: str = "invalid") -> Problem:
        if code not in PROBLEM_CODES:
            raise ValueError(f"unknown problem code {code!r}")
        self = super().__new__(cls, text)
        self.code = code
        return self

    def __reduce__(self) -> tuple[Any, ...]:
        return (Problem, (str(self), self.code))


class ReviewError(FullcastError):
    """A refused request, answer or remark. ``problems`` names each one; they are details:
    shown for a volume the owner has read, written to ``build/private/`` otherwise. Each
    problem is a ``Problem`` (a plain text counts as ``invalid``)."""

    def __init__(
        self,
        message: str,
        /,
        problems: list[str] | tuple[str, ...] = (),
        *,
        volume: str | None = None,
        project: Project | None = None,
        **params: int | float | os.PathLike[str],
    ) -> None:
        self.problems = list(problems)
        details = {f"problem {i}": p for i, p in enumerate(self.problems, 1)} or None
        super().__init__(message, details, volume=volume, project=project, **params)

    @property
    def codes(self) -> tuple[str, ...]:
        """The code of each problem, in order."""
        return tuple(getattr(p, "code", "invalid") for p in self.problems)

    @property
    def incomplete(self) -> bool:
        """Whether the only fault is a missing choice or decision: every problem is
        ``incomplete`` (and there is at least one)."""
        codes = self.codes
        return bool(codes) and all(code == "incomplete" for code in codes)


# -- ids and files ----------------------------------------------------------------------------


def new_id(existing: list[str]) -> str:
    """An id that sorts after every id of ``existing`` and after the present time: the date and
    time to the microsecond (UTC) and 4 random hex digits. Safe as a folder name."""
    now = datetime.now(UTC)
    if existing:
        last = datetime.strptime(max(existing)[:22], _ID_TIME).replace(tzinfo=UTC)
        if now <= last:
            now = last + timedelta(microseconds=1)
    return f"{now.strftime(_ID_TIME)}-{secrets.token_hex(2)}"


def read_json(path: Path) -> Any:
    """The JSON in ``path``; None when absent. Retries while the file is being replaced."""
    for attempt in range(5):
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return None
        except PermissionError:  # being replaced right now on Windows
            time.sleep(0.01 * (attempt + 1))
    return json.loads(path.read_text(encoding="utf-8"))


def write_json(path: Path, data: Any) -> None:
    atomic_write_text(path, json.dumps(data, ensure_ascii=False, indent=1) + "\n")


def now_text() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


# -- the model --------------------------------------------------------------------------------


@dataclass(frozen=True)
class Variant:
    media: str  # opaque name, the only one the page sees
    file: str  # the copy in media/
    label: str
    source: str  # where the sound was copied from (project-relative when inside)


@dataclass(frozen=True)
class Option:
    id: str
    text: str


@dataclass(frozen=True)
class Item:
    id: str
    question: str
    select: str
    facts: tuple[tuple[str, str], ...] = ()
    variants: tuple[Variant, ...] = ()
    defects: tuple[str, ...] = ()
    options: tuple[Option, ...] = ()
    other: bool = False
    transition: str | None = None  # kind transition: the registry entry asked about
    splices: tuple[float, ...] = ()  # kind transition: where each splice falls in the sound (s)

    @property
    def has_variants(self) -> bool:
        return bool(self.variants)


@dataclass(frozen=True)
class Request:
    id: str
    kind: str
    title: str
    volume: str | None
    anonymous: bool
    blind: bool
    voice: str | None
    items: tuple[Item, ...]
    created_at: str
    closed_at: str | None
    raw: Mapping[str, Any]
    # a transition request stored as given before such requests were checked: read without
    # its items; open, but neither displayable nor answerable
    legacy: bool = False

    @classmethod
    def from_json(cls, data: Mapping[str, Any]) -> Request:
        legacy = False
        if data["kind"] == "transition":
            try:
                items = [_transition_item(item) for item in data["items"]]
            except (KeyError, TypeError, ValueError, AttributeError):
                items, legacy = [], True
        else:
            items = [_item(item) for item in data["items"]]
        return cls(
            id=data["id"],
            kind=data["kind"],
            title=data["title"],
            volume=data.get("volume"),
            anonymous=bool(data.get("anonymous", False)),
            blind=bool(data.get("blind", False)),
            voice=data.get("voice"),
            items=tuple(items),
            created_at=data["created_at"],
            closed_at=data.get("closed_at"),
            raw=data,
            legacy=legacy,
        )

    def item(self, item_id: str) -> Item | None:
        return next((i for i in self.items if i.id == item_id), None)


def _item(item: Mapping[str, Any]) -> Item:
    return Item(
        id=item["id"],
        question=item["question"],
        select=item["select"],
        facts=tuple((f["label"], f["value"]) for f in item.get("facts", [])),
        variants=tuple(Variant(**v) for v in item.get("variants", [])),
        defects=tuple(item.get("defects", [])),
        options=tuple(Option(**o) for o in item.get("options", [])),
        other=bool(item.get("other", False)),
    )


def _transition_item(item: Mapping[str, Any]) -> Item:
    """An item of a transition request as ``request new`` stores it; ``ValueError`` (or a
    ``KeyError``, ``TypeError``) for one stored as given by an older version."""
    transition, splices = item["transition"], item["splices"]
    if not isinstance(transition, str) or not TRANSITION_ID.fullmatch(transition):
        raise ValueError("not a transition id")
    if not isinstance(splices, list) or not splices or not all(_is_number(s) for s in splices):
        raise ValueError("no splices")
    out = _item(item)
    if len(out.variants) != 1:
        raise ValueError("a transition item has one sound")
    return replace(out, transition=transition, splices=tuple(float(s) for s in splices))


def _is_number(value: object) -> bool:
    return isinstance(value, int | float) and not isinstance(value, bool)


# -- validation of a request file -------------------------------------------------------------


def _short(value: object) -> str:
    text = repr(value)
    return text if len(text) <= 60 else text[:57] + "..."


def _sniff(path: Path, suffix: str) -> bool:
    """Whether the first bytes of ``path`` are those of a ``suffix`` file."""
    with path.open("rb") as handle:
        head = handle.read(16)
    if suffix == ".wav":
        return head[:4] == b"RIFF" and head[8:12] == b"WAVE"
    if suffix == ".flac":
        return head[:4] == b"fLaC"
    if suffix == ".mp3":
        return head[:3] == b"ID3" or (len(head) > 1 and head[0] == 0xFF and head[1] & 0xE0 == 0xE0)
    return head[4:8] == b"ftyp"  # .m4a


def is_ambiguous_path(text: str) -> bool:
    """A path that is neither plainly relative nor plainly absolute: ``~``, a drive without a
    root (``C:take.wav``), a root without a drive on Windows or a backslash root (``\\take``)."""
    if text.startswith("~"):
        return True
    win = PureWindowsPath(text)
    if win.drive and not win.root:
        return True
    if win.root and not win.drive:
        return os.name == "nt" or not text.startswith("/")
    return False


class _Checker:
    """Collects every problem of a request file, each as ``where: what``."""

    def __init__(self, project: Project) -> None:
        self.project = project
        self.problems: list[str] = []

    def add(self, where: str, text: str, code: str = "invalid") -> None:
        self.problems.append(Problem(f"{where}: {text}", code))

    def keys(self, table: Mapping[str, Any], allowed: tuple[str, ...], where: str) -> None:
        for key in table:
            if key not in allowed:
                self.add(where, f"unknown key {key!r}; allowed: {', '.join(allowed)}")

    def text(
        self, table: Mapping[str, Any], key: str, where: str, *, limit: int = MAX_TEXT
    ) -> str | None:
        if key not in table:
            self.add(where, f"missing {key!r}")
            return None
        value = table[key]
        if not isinstance(value, str) or not value.strip():
            self.add(f"{where}.{key}", f"expected a non-empty text, got {_short(value)}")
            return None
        if len(value) > limit:
            self.add(f"{where}.{key}", f"longer than {limit} characters")
            return None
        return value

    def flag(self, table: Mapping[str, Any], key: str, where: str, default: bool) -> bool:
        value = table.get(key, default)
        if not isinstance(value, bool):
            self.add(f"{where}.{key}", f"expected true or false, got {_short(value)}")
            return default
        return value

    def name(self, value: object, where: str) -> str | None:
        if not isinstance(value, str) or not _NAME_RE.fullmatch(value):
            self.add(
                where, f"expected letters, digits, '-', '_' or '.' (1 to 64), got {_short(value)}"
            )
            return None
        return value

    def rows(self, value: object, keys: tuple[str, str], where: str) -> list[dict[str, str]]:
        if not isinstance(value, list):
            self.add(where, f"expected a list, got {_short(value)}")
            return []
        out = []
        for n, row in enumerate(value):
            spot = f"{where}[{n}]"
            if not isinstance(row, dict):
                self.add(spot, f"expected an object, got {_short(row)}")
                continue
            self.keys(row, keys, spot)
            got = {k: self.text(row, k, spot) for k in keys}
            if all(v is not None for v in got.values()):
                out.append(got)  # type: ignore[arg-type]
        return out

    def audio(self, value: object, where: str) -> Path | None:
        if not isinstance(value, str) or not value.strip():
            self.add(where, f"expected a path, got {_short(value)}")
            return None
        if is_ambiguous_path(value):
            self.add(
                where,
                f"ambiguous path {value!r}: give it relative to the work's folder or absolute",
            )
            return None
        path = Path(value) if Path(value).is_absolute() else Path(self.project.root) / value
        shown = public_path(self.project, path)
        if not path.is_file():
            self.add(where, f"file not found: {shown}")
            return None
        suffix = path.suffix.lower()
        if suffix not in AUDIO_FORMATS:
            self.add(where, f"unsupported sound {shown}: expected {', '.join(AUDIO_FORMATS)}")
            return None
        try:
            readable = _sniff(path, suffix)
        except OSError as error:
            self.add(where, f"cannot read {shown}: {error.strerror or error}")
            return None
        if not readable:
            self.add(where, f"not a readable {suffix[1:].upper()} file: {shown}")
            return None
        return path


def _check_item(
    check: _Checker, kind: str | None, item: object, n: int, seen: set[str], blind: bool
) -> tuple[dict[str, Any], list[Path | None]] | None:
    where = f"items[{n}]"
    if not isinstance(item, dict):
        check.add(where, f"expected an object, got {_short(item)}")
        return None
    check.keys(item, _ITEM_KEYS, where)
    item_id = check.name(item.get("id"), f"{where}.id")
    if item_id is not None:
        if item_id in seen:
            check.add(f"{where}.id", f"{item_id!r} is used by another item")
        seen.add(item_id)
        where = f"items[{n}] ({item_id})"
    question = check.text(item, "question", where)
    select = item.get("select", "one")
    if select not in SELECTS:
        check.add(f"{where}.select", f"expected one of {', '.join(SELECTS)}, got {_short(select)}")
    facts = check.rows(item.get("facts", []), ("label", "value"), f"{where}.facts")
    out: dict[str, Any] = {"id": item_id, "question": question, "select": select, "facts": facts}
    sources: list[Path | None] = []
    by_kind = _ITEM_CHECKS.get(kind) if kind is not None else None
    if by_kind is not None:  # an unknown kind is said once, by check_spec
        by_kind(check, item, where, out, sources, blind)
    return out, sources


# The rules of one kind of request for an item of a request file: each adds what it keeps to
# ``out`` and the sound of each variant to ``sources``.
_ItemCheck = Callable[
    [_Checker, dict[str, Any], str, dict[str, Any], list[Path | None], bool], None
]


def _item_with_variants(
    check: _Checker,
    item: dict[str, Any],
    where: str,
    out: dict[str, Any],
    sources: list[Path | None],
    blind: bool,
) -> None:
    """Kinds listen and voice: sounds to hear, and the defects the owner may tick."""
    for key in ("options", "other"):
        if key in item:
            check.add(f"{where}.{key}", "only for kind choice")
    _check_sounds(check, item, where, out, sources, blind)
    defects = item.get("defects", [])
    if not isinstance(defects, list) or not all(
        isinstance(d, str) and d.strip() and len(d) <= 200 for d in defects
    ):
        check.add(f"{where}.defects", f"expected a list of labels, got {_short(defects)}")
        defects = []
    elif len(set(defects)) != len(defects):
        check.add(f"{where}.defects", "a label is given twice")
    out["defects"] = defects


def _check_sounds(
    check: _Checker,
    item: dict[str, Any],
    where: str,
    out: dict[str, Any],
    sources: list[Path | None],
    blind: bool,
) -> None:
    """The sounds of an item: ``[{"label", "audio"}]``."""
    variants = item.get("variants")
    if not isinstance(variants, list) or not variants:
        check.add(f"{where}.variants", "expected a non-empty list of sounds")
        variants = []
    labels: set[str] = set()
    kept = []
    first = len(sources)
    for m, variant in enumerate(variants):
        spot = f"{where}.variants[{m}]"
        if not isinstance(variant, dict):
            check.add(spot, f"expected an object, got {_short(variant)}")
            continue
        check.keys(variant, ("label", "audio"), spot)
        label = check.text(variant, "label", spot, limit=200)
        if label is not None:
            if label in labels:
                check.add(f"{spot}.label", f"{label!r} is used by another variant")
            labels.add(label)
        sources.append(check.audio(variant.get("audio"), f"{spot}.audio"))
        kept.append({"label": label})
    out["variants"] = kept
    formats = {s.suffix.lower() for s in sources[first:] if s is not None}
    if blind and len(formats) > 1:
        check.add(
            f"{where}.variants",
            f"a blind item needs one sound format, got {', '.join(sorted(formats))}: "
            "the page would hear which is which",
        )


def _item_choice(
    check: _Checker,
    item: dict[str, Any],
    where: str,
    out: dict[str, Any],
    sources: list[Path | None],
    blind: bool,
) -> None:
    """Kind choice: options to pick, maybe a text of the owner's own, and maybe sounds that
    are only played (never blind, no defects: the answer is still an option)."""
    if out["select"] == "none":
        check.add(f"{where}.select", "a choice item takes one or several options, not none")
    if "defects" in item:
        check.add(f"{where}.defects", "only for kinds listen and voice")
    if "variants" in item:  # left out, the stored item has none either
        _check_sounds(check, item, where, out, sources, blind)
    options = item.get("options")
    if not isinstance(options, list) or not options:
        check.add(f"{where}.options", "expected a non-empty list of options")
        options = []
    ids: set[str] = set()
    kept_options = []
    for m, option in enumerate(options):
        spot = f"{where}.options[{m}]"
        if not isinstance(option, dict):
            check.add(spot, f"expected an object, got {_short(option)}")
            continue
        check.keys(option, ("id", "text"), spot)
        option_id = check.name(option.get("id"), f"{spot}.id")
        if option_id is not None:
            if option_id in ids:
                check.add(f"{spot}.id", f"{option_id!r} is used by another option")
            ids.add(option_id)
        kept_options.append({"id": option_id, "text": check.text(option, "text", spot)})
    out["options"] = kept_options
    out["other"] = check.flag(item, "other", where, True)


def _item_transition(
    check: _Checker,
    item: dict[str, Any],
    where: str,
    out: dict[str, Any],
    sources: list[Path | None],
    blind: bool,
) -> None:
    """Kind transition: the one listening sound of a registry entry, where its splices fall,
    and the defects the owner may tick; answered by keeping or refusing it."""
    _item_with_variants(check, item, where, out, sources, blind)
    if out["select"] != "one":
        check.add(f"{where}.select", "a transition item takes select one only")
    if len(out["variants"]) > 1:
        check.add(f"{where}.variants", "a transition item has exactly one sound")
    transition = item.get("transition")
    if not isinstance(transition, str) or not TRANSITION_ID.fullmatch(transition):
        check.add(
            f"{where}.transition",
            f"expected a registry entry like 'x00041', got {_short(transition)}",
        )
    out["transition"] = transition
    splices = item.get("splices")
    if (
        not isinstance(splices, list)
        or not splices
        or not all(_is_number(s) and s >= 0 for s in splices)
    ):
        check.add(
            f"{where}.splices",
            f"expected a non-empty list of seconds in the sound, got {_short(splices)}",
        )
        splices = []
    elif any(b <= a for a, b in zip(splices, splices[1:], strict=False)):
        check.add(f"{where}.splices", "expected increasing seconds")
    out["splices"] = [float(s) for s in splices]


_ITEM_CHECKS: dict[str, _ItemCheck] = {
    "listen": _item_with_variants,
    "voice": _item_with_variants,
    "choice": _item_choice,
    "transition": _item_transition,
}


# Said in the clear even for a volume past the boundary: fixed words, nothing of the request.
HIDDEN_FOR_GOOD = (
    "the local page would hide this request for good (its volume is past read_up_to, or it "
    'names no volume while read_up_to is set): make it anonymous ("anonymous": true, with '
    "nothing in it that tells the story past what the owner has read), or ask without the page"
)


def check_spec(
    project: Project, spec: object
) -> tuple[dict[str, Any], list[Path | None], list[str]]:
    """Check a request file. Returns the request to store (without ids, names nor dates), the
    sound of each variant in order, and every problem found."""
    check = _Checker(project)
    if not isinstance(spec, dict):
        check.add("request", f"expected a JSON object, got {_short(spec)}")
        return {}, [], check.problems
    check.keys(spec, _SPEC_KEYS, "request")
    kind = spec.get("kind")
    if kind not in KINDS:
        check.add("kind", f"expected one of {', '.join(KINDS)}, got {_short(kind)}")
        kind = None
    title = check.text(spec, "title", "request", limit=MAX_TITLE)
    volume = spec.get("volume")
    if volume is not None and (not isinstance(volume, str) or not _VOLUME_RE.fullmatch(volume)):
        check.add("volume", f"expected a volume name like 'vol03', got {_short(volume)}")
        volume = None
    anonymous = check.flag(spec, "anonymous", "request", False)
    if not anonymous and spoilers.is_hidden(project, volume):
        # the page would only count it: it could never be opened, heard nor answered there
        check.add("anonymous", HIDDEN_FOR_GOOD)
    blind = check.flag(spec, "blind", "request", False)
    if blind and kind not in ("listen", None):
        check.add("blind", "only for kind listen")
    voice = None
    if kind == "voice":
        voice = check.text(spec, "voice", "request", limit=200)
        if spec.get("volume") is None:  # (a wrong volume is said above)
            # answered in the Voices tab of its volume, by approving or refusing the voice
            check.add("volume", "a voice request names the volume whose voice is approved")
        elif volume is not None and project.is_restricted(volume):
            check.add(
                "volume",
                "past read_up_to the Voices tab takes no decision: use the "
                "anonymous audition and approval of the cast-voices skill instead",
            )
    elif "voice" in spec:
        check.add("voice", "only for kind voice")
    request: dict[str, Any] = {
        "kind": kind,
        "title": title,
        "volume": volume,
        "anonymous": anonymous,
        "blind": blind,
    }
    if kind == "voice":
        request["voice"] = voice
    items = spec.get("items")
    sources: list[Path | None] = []
    if not isinstance(items, list):
        check.add("items", f"expected a list, got {_short(items)}")
        items = []
    if kind in ("listen", "choice", "transition") and not items:
        check.add("items", "at least one item is needed")
    if kind == "voice" and items:
        # the Voices tab plays the voice's own references; sounds of a request are never heard
        check.add("items", "a voice request takes no items (empty list)")
        items = []
    kept: list[dict[str, Any]] = []
    seen: set[str] = set()
    for n, item in enumerate(items):
        result = _check_item(check, kind, item, n, seen, blind)
        if result is not None:
            kept.append(result[0])
            sources.extend(result[1])
    request["items"] = kept
    return request, sources, check.problems


# -- validation of an answer ------------------------------------------------------------------


_Fail = Callable[..., None]  # fail(text, key=None, code="invalid")


def _chosen_among(entry: dict[str, Any], allowed: list[str], what: str, fail: _Fail) -> list[str]:
    chosen = entry.get("chosen", [])
    if not isinstance(chosen, list) or not all(isinstance(c, str) for c in chosen):
        fail(f"expected a list of names, got {_short(chosen)}", "chosen")
        chosen = []
    for name in chosen:
        if name not in allowed:
            fail(f"{name!r} is not a {what} of this item", "chosen")
    if len(set(chosen)) != len(chosen):
        fail("a name is given twice", "chosen")
    return list(chosen)


def _other_text(item: Item, entry: dict[str, Any], out: dict[str, Any], fail: _Fail) -> None:
    other = entry.get("other")
    if other is not None:
        if not item.other:
            fail("this item takes no other text", "other")
        elif not isinstance(other, str) or not other.strip() or len(other) > MAX_TEXT:
            fail(f"expected a non-empty text, got {_short(other)}", "other")
        else:
            out["other"] = other


def _entry_with_variants(
    item: Item, entry: dict[str, Any], out: dict[str, Any], fail: _Fail
) -> None:
    """Kinds listen and voice: variants chosen by their opaque names, defects per variant."""
    allowed = [v.media for v in item.variants]
    out["chosen"] = _chosen_among(entry, allowed, "variant", fail)
    _other_text(item, entry, out, fail)
    _variant_defects(item, entry, out, fail)


def _variant_defects(item: Item, entry: dict[str, Any], out: dict[str, Any], fail: _Fail) -> None:
    """The defects ticked in each sound of the item, by its opaque name."""
    allowed = [v.media for v in item.variants]
    defects = entry.get("defects", {})
    if not isinstance(defects, dict):
        fail(f"expected an object, got {_short(defects)}", "defects")
        return
    for media, labels in defects.items():
        if media not in allowed:
            fail(f"{media!r} is not a variant of this item", "defects")
        elif not isinstance(labels, list) or not all(d in item.defects for d in labels):
            fail(f"expected labels among the item's defects, got {_short(labels)}", "defects")
        elif len(set(labels)) != len(labels):
            fail("a defect is given twice", "defects")
    out["defects"] = {k: list(v) for k, v in defects.items() if isinstance(v, list)}


def _entry_choice(item: Item, entry: dict[str, Any], out: dict[str, Any], fail: _Fail) -> None:
    """Kind choice: options chosen by their ids, or a text of the owner's own; no defect."""
    out["chosen"] = _chosen_among(entry, [o.id for o in item.options], "option", fail)
    _other_text(item, entry, out, fail)
    defects = entry.get("defects", {})
    if defects:
        fail("only for items with variants", "defects")
    elif not isinstance(defects, dict):
        fail(f"expected an object, got {_short(defects)}", "defects")
    else:
        out["defects"] = {}


def _entry_transition(item: Item, entry: dict[str, Any], out: dict[str, Any], fail: _Fail) -> None:
    """Kind transition: keep or refuse (neither a sound nor an option), defects in its sound."""
    out["chosen"] = _chosen_among(entry, list(TRANSITION_CHOICES), "choice", fail)
    if len(out["chosen"]) > 1:
        fail(f"give one of {' or '.join(TRANSITION_CHOICES)}, not both", "chosen")
    _other_text(item, entry, out, fail)
    _variant_defects(item, entry, out, fail)


# The rules of one kind of request for the answer to one of its items: each puts ``chosen``
# (and ``other``, ``defects`` when given) in ``out``.
_EntryCheck = Callable[[Item, dict[str, Any], dict[str, Any], _Fail], None]
_ENTRY_CHECKS: dict[str, _EntryCheck] = {
    "listen": _entry_with_variants,
    "voice": _entry_with_variants,
    "choice": _entry_choice,
    "transition": _entry_transition,
}


def _check_entry(
    kind: str, item: Item, entry: object, complete: bool, problems: list[str]
) -> dict[str, Any] | None:
    where = f"items.{item.id}"

    def fail(text: str, key: str | None = None, code: str = "invalid") -> None:
        problems.append(Problem(f"{where}{'.' + key if key else ''}: {text}", code))

    if not isinstance(entry, dict):
        fail(f"expected an object, got {_short(entry)}")
        return None
    by_kind = _ENTRY_CHECKS.get(kind)
    if by_kind is None:
        fail(f"a request of kind {_short(kind)} takes no answer here")
        return None
    for key in entry:
        if key not in _ENTRY_KEYS:
            fail(f"unknown key {key!r}; allowed: {', '.join(_ENTRY_KEYS)}")
    out: dict[str, Any] = {}
    skipped = entry.get("skipped", False)
    if not isinstance(skipped, bool):
        fail(f"expected true or false, got {_short(skipped)}", "skipped")
        skipped = False
    out["skipped"] = skipped
    by_kind(item, entry, out, fail)
    remark = entry.get("remark", "")
    if not isinstance(remark, str) or len(remark) > MAX_TEXT:
        fail(f"expected a text of at most {MAX_TEXT} characters", "remark")
        remark = ""
    out["remark"] = remark
    given = len(out["chosen"]) + (1 if "other" in out else 0)
    if skipped and (given or out.get("defects")):
        fail("a skipped item takes no choice and no defect", "skipped")
    elif complete and not skipped:
        if item.select == "one" and given != 1:
            fail(
                f"select one: give exactly one choice (chosen or other), got {given}",
                code="incomplete",
            )
        elif item.select == "several" and given < 1:
            fail(
                "select several: give at least one choice (chosen or other), or skip the item",
                code="incomplete",
            )
        elif item.select == "none" and given:
            fail("select none: this item takes no choice, only defects and a remark")
    return out


def check_answer(
    request: Request, answer: object, complete: bool
) -> tuple[dict[str, Any], list[str]]:
    """Check an answer (a draft when not ``complete``). Returns it normalised, and the
    problems (each a ``Problem``)."""
    problems: list[str] = []
    if not isinstance(answer, dict):
        return {}, [Problem(f"answer: expected an object, got {_short(answer)}")]
    for key in answer:
        if key not in _ANSWER_KEYS:
            problems.append(
                Problem(f"answer: unknown key {key!r}; allowed: {', '.join(_ANSWER_KEYS)}")
            )
    items = answer.get("items", {})
    out: dict[str, Any] = {"items": {}}
    if not isinstance(items, dict):
        problems.append(Problem(f"items: expected an object, got {_short(items)}"))
        items = {}
    for item_id, entry in items.items():
        item = request.item(item_id)
        if item is None:
            problems.append(Problem(f"items: {_short(item_id)} is not an item of this request"))
            continue
        normal = _check_entry(request.kind, item, entry, complete, problems)
        if normal is not None:
            out["items"][item_id] = normal
    if complete:
        for item in request.items:
            if item.id not in items:
                text = f"items: no answer for {item.id!r} (answer it or skip it)"
                problems.append(Problem(text, "incomplete"))
    decision = answer.get("decision")
    if request.kind == "voice":
        if decision is not None and decision not in DECISIONS:
            problems.append(
                Problem(f"decision: expected one of {', '.join(DECISIONS)}, got {_short(decision)}")
            )
        elif decision is None and complete:
            problems.append(
                Problem(
                    f"decision: a voice request is answered by {' or '.join(DECISIONS)}",
                    "incomplete",
                )
            )
        elif decision is not None:
            out["decision"] = decision
    elif decision is not None:
        problems.append(Problem("decision: only for kind voice"))
    return out, problems


# -- the store --------------------------------------------------------------------------------


class RequestStore:
    """The requests of one work."""

    def __init__(self, project: Project) -> None:
        self.project = project
        self.base = Path(project.root).joinpath(*REQUESTS_DIR.parts)

    # -- reading ------------------------------------------------------------------------------

    def ids(self) -> list[str]:
        """Every request, oldest first."""
        if not self.base.is_dir():
            return []
        return sorted(
            p.name
            for p in self.base.iterdir()
            if ID_RE.fullmatch(p.name) and (p / "request.json").is_file()
        )

    def folder(self, request_id: str) -> Path:
        if not isinstance(request_id, str) or not ID_RE.fullmatch(request_id):
            raise ReviewError("not a request id (expected the id `fullcast request new` printed)")
        folder = self.base / request_id
        if not (folder / "request.json").is_file():
            raise ReviewError(
                "no request {where}", where=PurePosixPath(*REQUESTS_DIR.parts, request_id)
            )
        return folder

    def load(self, request_id: str) -> Request:
        path = self.folder(request_id) / "request.json"
        try:
            data = read_json(path)
            return Request.from_json(data)
        except (ValueError, KeyError, TypeError, AttributeError):
            raise ReviewError("{path}: unreadable request", path=path) from None

    def state(self, request: Request) -> str:
        """``closed``, ``answered`` or ``open``."""
        if request.closed_at:
            return "closed"
        if (self.base / request.id / "answer.json").is_file():
            return "answered"
        return "open"

    def is_hidden(self, request: str | Request) -> bool:
        """Whether the page may show nothing of it (past ``read_up_to`` and not anonymous)."""
        if isinstance(request, str):
            request = self.load(request)
        return spoilers.is_hidden(self.project, request.volume) and not request.anonymous

    def count_hidden(self, state: str | None = None) -> int:
        """Requests the page may only count; ``state`` keeps one state only."""
        count = 0
        for request_id in self.ids():
            request = self.load(request_id)
            if self.is_hidden(request) and (state is None or self.state(request) == state):
                count += 1
        return count

    def _refuse_if_hidden(self, request_id: str) -> None:
        if self.is_hidden(request_id):
            raise ReviewError("this request is past read_up_to: nothing of it is given here")

    def answer(self, request_id: str) -> dict[str, Any] | None:
        """For the page: the submitted answer, with its key; None before submission. Refused
        for a request the spoiler rule hides."""
        self._refuse_if_hidden(request_id)
        return self.answer_ungated(request_id)

    def answer_ungated(self, request_id: str) -> dict[str, Any] | None:
        """The answer whatever the spoiler rule: for the terminal commands only, which apply
        the rule to what they print. Never give it to the page."""
        data = read_json(self.folder(request_id) / "answer.json")
        return data if isinstance(data, dict) else None

    def draft(self, request_id: str) -> dict[str, Any] | None:
        """For the page: the last draft saved; None when absent or unreadable (the page starts
        again). Refused for a request the spoiler rule hides."""
        self._refuse_if_hidden(request_id)
        try:
            data = read_json(self.folder(request_id) / "draft.json")
        except (ValueError, OSError):
            return None
        return data if isinstance(data, dict) else None

    # -- what the page receives ----------------------------------------------------------------

    def page_view(self, request_id: str) -> dict[str, Any] | None:
        """What the page may receive; None when the spoiler rule hides the request. Sounds are
        named by opaque names only; a blind request has no label and no key."""
        return self.view_of(self.load(request_id))

    def view_of(self, request: Request) -> dict[str, Any] | None:
        """``page_view`` of a request already read (one read: the page's server builds its
        view from the same ``Request`` it checked)."""
        if self.is_hidden(request):
            return None
        state = self.state(request)
        view: dict[str, Any] = {
            "id": request.id,
            "kind": request.kind,
            "title": request.title,
            "volume": request.volume,
            "anonymous": request.anonymous,
            "state": state,
            "created_at": request.created_at,
            "displayable": not request.legacy,
        }
        if request.legacy:
            return view
        view["blind"] = request.blind
        if request.voice is not None:
            view["voice"] = request.voice
        view["items"] = [self._item_view(request, item) for item in request.items]
        draft = self.draft(request.id) if state == "open" else None
        view["draft"] = (
            {k: draft[k] for k in ("items", "decision", "saved_at") if k in draft}
            if draft
            else None
        )
        return view

    @staticmethod
    def _item_view(request: Request, item: Item) -> dict[str, Any]:
        out: dict[str, Any] = {
            "id": item.id,
            "question": item.question,
            "select": item.select,
            "facts": [{"label": label, "value": value} for label, value in item.facts],
        }
        if request.kind in VARIANT_KINDS or item.has_variants:  # a choice may have sounds
            out["variants"] = [
                {"media": v.media} if request.blind else {"media": v.media, "label": v.label}
                for v in item.variants
            ]
        if request.kind in VARIANT_KINDS:
            out["defects"] = list(item.defects)
        else:
            out["options"] = [{"id": o.id, "text": o.text} for o in item.options]
            out["other"] = item.other
        if request.kind == "transition":
            out["transition"] = item.transition
            out["splices"] = list(item.splices)
        return out

    def media_path(self, request_id: str, media: str) -> Path:
        """The file of one sound, by its opaque name. Never for a hidden request."""
        request = self.load(request_id)
        if self.is_hidden(request):
            raise ReviewError("this request is past read_up_to: its sounds are not served")
        for item in request.items:
            for variant in item.variants:
                if variant.media == media:
                    return self.base / request.id / "media" / variant.file
        raise ReviewError("no such sound in this request")

    # -- the AI's side ------------------------------------------------------------------------

    def create(self, spec: object) -> str:
        """Check a request file and make the request; returns its id. Every problem is named
        at once; nothing is left of a refused or failed request."""
        request, sources, problems = check_spec(self.project, spec)
        if problems:
            said = f"anonymous: {HIDDEN_FOR_GOOD}"
            hidden = said in problems
            raise ReviewError(
                "request refused: {count} problem(s)" + (f"; among them, {said}" if hidden else ""),
                [p for p in problems if p != said],  # the others may hold story text
                volume=request.get("volume"),
                project=self.project,
                count=len(problems),
            )
        self.base.mkdir(parents=True, exist_ok=True)
        existing = [p.name.lstrip(".").split(".")[0] for p in self.base.iterdir()]
        request_id = new_id([n for n in existing if ID_RE.fullmatch(n)])
        tmp = self.base / f".{request_id}.tmp"
        try:
            (tmp / "media").mkdir(parents=True)
            self._copy_media(request, sources, tmp / "media")
            request = {
                "format": FORMAT,
                "id": request_id,
                "created_at": now_text(),
                **request,
                "closed_at": None,
            }
            write_json(tmp / "request.json", request)
            tmp.rename(self.base / request_id)
        except BaseException:
            shutil.rmtree(tmp, ignore_errors=True)
            raise
        return request_id

    def _copy_media(self, request: dict[str, Any], sources: list[Path | None], media: Path) -> None:
        """Copy each sound under a fresh opaque name; draw the order of a blind request."""
        drawn = secrets.SystemRandom()
        used: set[str] = set()
        queue = iter(sources)
        for item in request["items"]:
            pairs = [(variant, next(queue)) for variant in item.get("variants", [])]
            if request["blind"]:  # before copying: nothing on disk follows the given order
                drawn.shuffle(pairs)
            variants = []
            for variant, source in pairs:
                assert source is not None  # checked
                name = secrets.token_hex(6)
                while name in used:
                    name = secrets.token_hex(6)
                used.add(name)
                file = name + source.suffix.lower()
                shutil.copyfile(source, media / file)
                variants.append(
                    {
                        "media": name,
                        "file": file,
                        "label": variant["label"],
                        "source": public_path(self.project, source),
                    }
                )
            if "variants" in item:
                item["variants"] = variants

    def close(self, request_id: str) -> None:
        """Mark a request closed: the AI is done with it. Closing twice changes nothing."""
        path = self.folder(request_id) / "request.json"
        with _lock(path.parent):
            data = read_json(path)
            if not data.get("closed_at"):
                data["closed_at"] = now_text()
                write_json(path, data)

    # -- the page's side ----------------------------------------------------------------------

    def _answerable(self, request: Request) -> None:
        if self.is_hidden(request):
            raise ReviewError("this request is past read_up_to: it cannot be answered here")
        if request.legacy:
            raise ReviewError("this transition request was made by an older version: ask again")
        state = self.state(request)
        if state != "open":
            raise ReviewError(f"this request is {state}: it takes no more answers")

    def save_draft(self, request_id: str, answer: object) -> None:
        """Keep a partial answer; any number of times before submission."""
        with _lock(self.folder(request_id)):
            request = self.load(request_id)
            self._answerable(request)
            normal, problems = check_answer(request, answer, complete=False)
            if problems:
                raise ReviewError(
                    "draft refused: {count} problem(s)", problems, count=len(problems)
                )
            write_json(
                self.base / request.id / "draft.json",
                {"format": FORMAT, "saved_at": now_text(), **normal},
            )

    def submit(self, request_id: str, answer: object) -> None:
        """Record the answer, with the key, and remove the draft. Every item must be answered
        or skipped; a submitted or closed request takes no more answers. Answers are taken
        one at a time per request in this process, and ``answer.json`` is never replaced,
        whatever another process does."""
        with _lock(self.folder(request_id)):
            self._submit(request_id, answer)

    def _submit(self, request_id: str, answer: object) -> None:
        request = self.load(request_id)
        self._answerable(request)
        normal, problems = check_answer(request, answer, complete=True)
        if problems:
            raise ReviewError("answer refused: {count} problem(s)", problems, count=len(problems))
        key: dict[str, dict[str, Any]] = {}
        for item in request.items:
            if not item.has_variants or request.kind == "choice":
                continue  # the sounds of a choice are only played: its answer is its options
            labels = {v.media: v.label for v in item.variants}
            key[item.id] = {
                v.media: {"label": v.label, "source": v.source, "position": n}
                for n, v in enumerate(item.variants, 1)
            }
            entry = normal["items"][item.id]
            if request.kind == "transition":  # keep or refuse: no sound's name
                entry["chosen_labels"] = list(entry["chosen"])
            else:
                entry["chosen_labels"] = [labels[m] for m in entry["chosen"]]
            entry["defects_by_label"] = {labels[m]: d for m, d in entry.get("defects", {}).items()}
        folder = self.base / request.id
        record = {
            "format": FORMAT,
            "request": request.id,
            "submitted_at": now_text(),
            **normal,
            "key": key,
        }
        self._answerable(self.load(request.id))  # closed or answered meanwhile by another process
        _write_once(folder / "answer.json", json.dumps(record, ensure_ascii=False, indent=1) + "\n")
        (folder / "draft.json").unlink(missing_ok=True)


_LOCKS: dict[Path, threading.Lock] = {}
_LOCKS_GUARD = threading.Lock()


def _lock(folder: Path) -> threading.Lock:
    """The lock of one request in this process: drafts, submission and closing in turn."""
    with _LOCKS_GUARD:
        return _LOCKS.setdefault(folder.resolve(), threading.Lock())


def _write_once(path: Path, text: str) -> None:
    """Write ``path`` whole, only if it does not exist yet: a temp file, then a hard link,
    which never replaces a file (``ReviewError`` if one is there). On a file system without
    hard links, an exclusive marker file takes the link's place."""
    tmp = path.parent / f"{path.name}.{secrets.token_hex(8)}.tmp"
    try:
        with open(tmp, "x", encoding="utf-8", newline="") as handle:
            handle.write(text)
        try:
            os.link(tmp, path)
        except FileExistsError:
            raise ReviewError("this request is answered: it takes no more answers") from None
        except OSError:  # no hard links here
            marker = path.parent / f"{path.name}.taken"
            try:
                os.close(os.open(marker, os.O_WRONLY | os.O_CREAT | os.O_EXCL))
            except FileExistsError:
                raise ReviewError("this request is answered: it takes no more answers") from None
            if path.exists():
                raise ReviewError("this request is answered: it takes no more answers") from None
            os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)
