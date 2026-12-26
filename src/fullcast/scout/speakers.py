"""The speakers table, ``media/speakers.tsv``: which subtitle speaker is which voice of the book
(skills/reference/media.md, "The speakers table").

A **hidden** line keeps only ``PUBLIC_WHEN_HIDDEN`` in ``media/speakers.tsv``, its id in place
of its speaker; its other columns wait in ``media-store/speakers/<dub>.tsv``. In memory a
``Row`` always carries the real speaker name, whichever file it came from.
"""

from __future__ import annotations

import dataclasses
import hashlib
import re
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from fullcast import filememo
from fullcast.media import paths
from fullcast.media.boundary import is_readable
from fullcast.media.config import MediaConfig, MediaItemRef
from fullcast.media.subtitles import cues_path, read_cues, same_speaker, speaker_names
from fullcast.scout import store
from fullcast.scout.errors import ScoutError
from fullcast.spoilers import atomic_write_text

if TYPE_CHECKING:
    from fullcast.project import Project

COLUMNS = (
    "id", "dub", "speaker", "media_items", "volume", "voice", "label", "use", "same_as", "split",
    "recheck", "aliases", "note",
)  # fmt: skip
PUBLIC_WHEN_HIDDEN = ("id", "dub", "speaker", "use")
TABLE_NAME = "speakers.tsv"
USES = ("yes", "no")
ALIAS_SEPARATOR = "|"
HELD_COLUMN = "held"  # in the store's files only: the unread media items that name the line

_GROUP_RE = re.compile(r"group-\d{4}")
_VOLUME_RE = re.compile(r"vol\d{2}")
_RANGE_RE = re.compile(r"([a-z0-9][a-z0-9-]{0,23}):([a-z0-9]{1,12})(?:-([a-z0-9]{1,12}))?")
_DIGITS = re.compile(r"(\d+)")


@dataclass(frozen=True)
class Row:
    id: str
    dub: str
    speaker: str
    media_items: str = ""
    volume: str = ""
    voice: str = ""
    label: str = ""
    use: str = "yes"
    same_as: str = ""
    split: str = ""
    recheck: str = ""
    aliases: tuple[str, ...] = ()
    note: str = ""

    def names(self) -> tuple[str, ...]:
        return (self.speaker, *self.aliases)


@dataclass(frozen=True)
class Table:
    rows: tuple[Row, ...]
    stamp: str
    conflicts: tuple[str, ...] = ()

    def row(self, ident: str) -> Row:
        for row in self.rows:
            if row.id == ident:
                return row
        raise ScoutError("no line of that id in media/speakers.tsv", {"id": ident}, code="row")

    def of_dub(self, dub: str) -> list[Row]:
        return [row for row in self.rows if row.dub == dub]

    def find(self, dub: str, name: str) -> list[Row]:
        """The lines of ``name``: case and edge spaces ignored, a final parenthesis left out
        (``Brann (dialect)`` is Brann), aliases included."""
        names, _ = speaker_names(name, ())
        wanted = names[0] if names else name
        return [
            row
            for row in self.of_dub(dub)
            if any(same_speaker(wanted, known) for known in row.names())
        ]

    def of_voice(self, voice: str, volume: str | None) -> list[Row]:
        """The general lines of ``voice``, plus its lines for ``volume`` when given."""
        return [
            row
            for row in self.rows
            if row.voice == voice and (not row.volume or row.volume == volume)
        ]

    def with_row(self, row: Row) -> Table:
        """Add ``row``, or replace the line of the same id in its place."""
        if any(r.id == row.id for r in self.rows):
            rows = tuple(row if r.id == row.id else r for r in self.rows)
        else:
            rows = (*self.rows, row)
        return dataclasses.replace(self, rows=rows)


# -- media item ranges ----------------------------------------------------------------------------


def parse_ranges(text: str) -> list[tuple[str, str, str]]:
    """``"serie-s1:e01-e12, serie-sp:e01"`` -> ``[("serie-s1", "e01", "e12"),
    ("serie-sp", "e01", "e01")]``."""
    found = []
    for piece in (p.strip() for p in text.split(",")):
        if not piece:
            continue
        match = _RANGE_RE.fullmatch(piece)
        if match is None:
            raise ScoutError(
                "media items are given as <source>:<first>-<last>, separated by commas, "
                "such as serie-s1:e01-e12, serie-sp:e01",
                {"media_items": text},
                code="ranges",
            )
        source, first, last = match.groups()
        found.append((source, first, last or first))
    return found


def within(ranges: list[tuple[str, str, str]], ref: MediaItemRef) -> bool:
    """Whether ``ref`` is in one of ``ranges`` (from ``parse_ranges``)."""
    return _within(ranges, ref)


def _key(code: str) -> tuple:
    return tuple(int(p) if p.isdigit() else p for p in _DIGITS.split(code) if p)


def _within(ranges: list[tuple[str, str, str]], ref: MediaItemRef) -> bool:
    return any(
        ref.source == source and _key(first) <= _key(ref.code) <= _key(last)
        for source, first, last in ranges
    )


def _overlap(a: list[tuple[str, str, str]], b: list[tuple[str, str, str]]) -> bool:
    return any(
        sa == sb and _key(fa) <= _key(lb) and _key(fb) <= _key(la)
        for sa, fa, la in a
        for sb, fb, lb in b
    )


def _same_speaker_rows(table: Table, row: Row) -> list[Row]:
    """The other general lines of the same speaker in the same dub."""
    return [
        other
        for other in table.of_dub(row.dub)
        if other.id != row.id and not other.volume and same_speaker(other.speaker, row.speaker)
    ]


def covered(config: MediaConfig, table: Table, row: Row) -> list[MediaItemRef]:
    """The media items of the dub the line holds for: its ranges; without one, for a general line,
    those no other general line of the same speaker covers; for a line of a volume, all."""
    refs = config.refs(row.dub)
    if row.media_items:
        ranges = parse_ranges(row.media_items)
        return [ref for ref in refs if _within(ranges, ref)]
    if row.volume:
        return refs
    taken = [parse_ranges(o.media_items) for o in _same_speaker_rows(table, row) if o.media_items]
    return [ref for ref in refs if not any(_within(ranges, ref) for ranges in taken)]


def _folded(name: str) -> str:
    """A name as ``same_speaker`` compares it."""
    return name.strip().casefold()


# by cues file: its stamp when read, and the names its lines say (None: unreadable)
_SAID: dict[Path, tuple[tuple[int, ...], frozenset[str] | None]] = {}


def _names_said(project: Project, ref: MediaItemRef) -> frozenset[str]:
    return frozenset(_folded(name) for cue in read_cues(project, ref) for name in cue.speakers)


def _said(project: Project, ref: MediaItemRef) -> frozenset[str] | None:
    """The speaker names the media item's subtitle lines say, folded; None when its cues cannot
    be read. Kept while the file does not change (``filememo.stamp_of``), in a command as in
    the page: every line of the table asks every media item it covers, and a table of some
    hundred lines read each file as many times. Raises ``OSError`` when the file is not
    there."""
    path = cues_path(project, ref)
    stamp = filememo.stamp(path)
    if stamp is None:
        raise FileNotFoundError(path)
    kept = _SAID.get(path)
    if kept is None or kept[0] != stamp:
        try:
            names = filememo.read("cue names", path, lambda: _names_said(project, ref))
        except ValueError:
            names = None
        kept = _SAID[path] = (stamp, names)
    return kept[1]


def _heard_names(project: Project, ref: MediaItemRef, row: Row) -> set[int] | None:
    """Which of the line's names (by rank in ``row.names()``) a subtitle line of the media item
    says, a shared line included; None when the media item's cues are not there (its absence
    proves nothing). A group has no name in the subtitles: its media items are its range, every
    name heard."""
    names = row.names()
    if _GROUP_RE.fullmatch(row.speaker):
        return set(range(len(names)))
    try:
        said = _said(project, ref)
    except OSError:
        return None
    if said is None:
        return set()  # unreadable: the media item proves nothing
    return {i for i, known in enumerate(names) if _folded(known) in said}


def _stored_held(project: Project, dub: str) -> dict[str, tuple[str, ...]]:
    """The ``held`` column of the store's file of ``dub``: by line id, the unread media items
    whose subtitles named one of its names."""
    try:
        text = store.store_speakers_path(project, dub).read_text(encoding="utf-8")
    except FileNotFoundError:
        return {}
    lines = [line.split("\t") for line in text.splitlines() if line.strip()]
    if not lines or HELD_COLUMN not in lines[0]:
        return {}
    header = [cell.strip() for cell in lines[0]]
    found = {}
    for cells in lines[1:]:
        values = dict(zip(header, (c.strip() for c in cells), strict=False))
        held = tuple(e.strip() for e in values.get(HELD_COLUMN, "").split(",") if e.strip())
        if values.get("id") and held:
            found[values["id"]] = held
    return found


def _hearing(
    project: Project, config: MediaConfig, table: Table, row: Row
) -> tuple[set[int], set[int], tuple[str, ...]]:
    """The names heard in the media items the line covers, those heard in readable ones, and the
    unread media items the store holds the line hidden for (``held``): a hidden media item whose
    cues name a name heard in no readable media item enters; one kept from before stays while its
    cues are missing, it is still hidden and the line still has a name heard in no readable one."""
    before = set(_stored_held(project, row.dub).get(row.id, ()))
    heard: set[int] = set()
    heard_readable: set[int] = set()
    unread: dict[MediaItemRef, set[int] | None] = {}
    for ref in covered(config, table, row):
        found = _heard_names(project, ref, row)
        if is_readable(project, config, ref):
            heard_readable |= found or set()
        else:
            unread[ref] = found
        heard |= found or set()
    lacking = set(range(len(row.names()))) - heard_readable
    held = tuple(
        str(ref)
        for ref, found in unread.items()
        if (found & lacking if found is not None else lacking and str(ref) in before)
    )
    return heard, heard_readable, held


def held_media_items(
    project: Project, config: MediaConfig, table: Table, row: Row
) -> tuple[str, ...]:
    """The unread media items the store holds the line hidden for (see ``_hearing``)."""
    if project.read_up_to is None:
        return ()
    return _hearing(project, config, table, row)[2]


def is_hidden(
    project: Project, config: MediaConfig, table: Table, row: Row, shown: set[str] | None
) -> bool:
    """Hidden when no readable media item it covers names its speaker, when one of its names
    (speaker or alias) is heard in the media items it covers but in no readable one, when the
    store still holds it for an unread media item whose cues are missing, when it is for a hidden
    volume, or when its voice is not one ``cast show`` would name. A name heard nowhere (a
    spelling typed by hand) decides nothing. Never without a boundary."""
    if project.read_up_to is None:
        return False
    if row.volume and project.is_restricted(row.volume):
        return True
    if row.voice and shown is not None and row.voice not in shown:
        return True
    heard, heard_readable, held = _hearing(project, config, table, row)
    return not heard_readable or bool(heard - heard_readable) or bool(held)


# -- the files ---------------------------------------------------------------------------------


def table_path(project: Project) -> Path:
    return paths.media_dir(project) / TABLE_NAME


def _clean(value: str) -> str:
    return " ".join(value.split("\t")).replace("\r", " ").replace("\n", " ").strip()


def read_rows(path: Path) -> tuple[list[Row], list[str]]:
    """The lines of a table file (missing: none) and its comment lines."""
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return [], []
    rows: list[Row] = []
    comments: list[str] = []
    header: list[str] | None = None
    for line in text.splitlines():
        if line.startswith("#"):
            comments.append(line)
            continue
        if not line.strip():
            continue
        cells = line.split("\t")
        if header is None:
            header = [cell.strip() for cell in cells]
            continue
        values = {name: cell.strip() for name, cell in zip(header, cells, strict=False)}
        fields = {name: values.get(name, "") for name in COLUMNS if name != "aliases"}
        fields["use"] = fields["use"] or "yes"
        aliases = tuple(
            a.strip() for a in values.get("aliases", "").split(ALIAS_SEPARATOR) if a.strip()
        )
        rows.append(Row(**fields, aliases=aliases))
    return rows, comments


def _cells(row: Row, public_only: bool = False) -> list[str]:
    cells = []
    for name in COLUMNS:
        if public_only and name not in PUBLIC_WHEN_HIDDEN:
            cells.append("")
        elif name == "aliases":
            cells.append(ALIAS_SEPARATOR.join(_clean(a) for a in row.aliases))
        else:
            cells.append(_clean(getattr(row, name)))
    return cells


def _render(lines: list[list[str]], comments: list[str]) -> str:
    body = [*comments, "\t".join(COLUMNS), *("\t".join(cells) for cells in lines)]
    return "\n".join(body) + "\n"


def _render_store(rows: list[Row], held: dict[str, tuple[str, ...]]) -> str:
    """A store file: every column, then ``held``."""
    header = "\t".join((*COLUMNS, HELD_COLUMN))
    body = ["\t".join((*_cells(r), ",".join(held.get(r.id, ())))) for r in rows]
    return "\n".join([header, *body]) + "\n"


def _stamp(path: Path) -> str:
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except FileNotFoundError:
        return ""


def _stub(row: Row) -> Row:
    """What ``media/speakers.tsv`` keeps of a hidden line."""
    speaker = row.speaker if _GROUP_RE.fullmatch(row.speaker) else row.id
    return Row(id=row.id, dub=row.dub, speaker=speaker, use=row.use)


def _merge(readable: Row, stored: Row) -> tuple[Row, bool]:
    """The readable line filled from the store; conflict when a filled column differs."""
    values = {}
    conflict = False
    for field in dataclasses.fields(Row):
        name = field.name
        mine, theirs = getattr(readable, name), getattr(stored, name)
        if name in ("id", "dub", "use"):
            values[name] = mine
            continue
        if name == "speaker" and mine == readable.id:
            mine = ""
        if not mine:
            values[name] = theirs
        else:
            conflict = conflict or (bool(theirs) and theirs != mine)
            values[name] = mine
    return Row(**values), conflict


def _store_files(project: Project) -> list[Path]:
    folder = paths.store_dir(project) / store.SPEAKERS_DIR
    return sorted(folder.glob("*.tsv")) if folder.is_dir() else []


def load_table(project: Project) -> Table:
    """``media/speakers.tsv`` merged by id with ``media-store/speakers/<dub>.tsv``."""
    path = table_path(project)
    readable, _ = read_rows(path)
    stored = {row.id: row for p in _store_files(project) for row in read_rows(p)[0]}
    rows: list[Row] = []
    conflicts: list[str] = []
    for row in readable:
        if row.id in stored:
            row, conflict = _merge(row, stored.pop(row.id))
            if conflict:
                conflicts.append(row.id)
        rows.append(row)
    rows += stored.values()
    return Table(rows=tuple(rows), stamp=_stamp(path), conflicts=tuple(conflicts))


def _problems(table: Table) -> list[str]:
    problems = []
    ids = {row.id for row in table.rows}
    for row in table.rows:
        if row.use not in USES:
            problems.append(f"{row.id}: use is yes or no")
        if row.volume and not _VOLUME_RE.fullmatch(row.volume):
            problems.append(f"{row.id}: volume is volNN")
        if row.same_as:
            if row.same_as not in ids:
                problems.append(f"{row.id}: same_as names no line")
            elif table.row(row.same_as).same_as:
                problems.append(
                    f"{row.id}: same_as names a line that is itself the same as another"
                )
        if row.media_items:
            try:
                parse_ranges(row.media_items)
            except ScoutError:
                problems.append(f"{row.id}: media items are <source>:<first>-<last>, by commas")
    general = [r for r in table.rows if not r.volume and r.media_items]
    for i, a in enumerate(general):
        for b in general[i + 1 :]:
            if a.dub == b.dub and same_speaker(a.speaker, b.speaker):
                try:
                    if _overlap(parse_ranges(a.media_items), parse_ranges(b.media_items)):
                        problems.append(f"{a.id}, {b.id}: their media items overlap")
                except ScoutError:
                    pass  # told above
    return problems


def _write_if_changed(path: Path, text: str | None) -> None:
    """Write ``text``, or remove the file when None; untouched when already so."""
    if text is None:
        path.unlink(missing_ok=True)
        return
    try:
        if path.read_text(encoding="utf-8") == text:
            return
    except FileNotFoundError:
        pass
    atomic_write_text(path, text)


def save_table(project: Project, config: MediaConfig, table: Table, *, expect: str | None) -> Table:
    """Put each line in its place: readable, whole in ``media/speakers.tsv``; hidden, its public
    columns there and the whole line in the store. The new place is written first, the old one
    cleared after; a conflicting line found by ``load_table`` is left as both files hold it."""
    path = table_path(project)
    problems = _problems(table)
    if problems:
        raise ScoutError(
            "media/speakers.tsv: {count} problem(s), nothing written",
            "\n".join(problems),
            code="table",
            project=project,
            count=len(problems),
        )
    if expect is not None and _stamp(path) != expect:
        raise ScoutError(
            "{path} changed since it was read: read it again, then retry",
            code="table_changed",
            path=path,
        )
    shown = None
    if table.rows and project.read_up_to is not None:
        from fullcast.casting.commands import shown_voices

        shown = shown_voices(project)
    on_disk, comments = read_rows(path)
    raw = {row.id: row for row in on_disk}
    old_store = {p.stem: {r.id: r for r in read_rows(p)[0]} for p in _store_files(project)}
    held = {ident: h for dub in old_store for ident, h in _stored_held(project, dub).items()}
    lines: list[list[str]] = []
    hidden: dict[str, dict[str, Row]] = {}
    for row in table.rows:
        if row.id in table.conflicts:
            kept = old_store.get(row.dub, {}).get(row.id)
            if kept is not None:
                hidden.setdefault(row.dub, {})[row.id] = kept
            lines.append(_cells(raw.get(row.id, row)))
        elif is_hidden(project, config, table, row, shown):
            held[row.id] = held_media_items(project, config, table, row)
            hidden.setdefault(row.dub, {})[row.id] = row
            lines.append(_cells(_stub(row), public_only=True))
        else:
            lines.append(_cells(row))
    # 1. the store gains its new lines, keeping the ones about to leave it
    for dub, rows in hidden.items():
        store.ensure_store(project)
        merged = {**old_store.get(dub, {}), **rows}
        _write_if_changed(
            store.store_speakers_path(project, dub),
            _render_store(list(merged.values()), held),
        )
    # 2. the readable file
    if lines or path.exists():
        _write_if_changed(path, _render(lines, comments))
    # 3. the store loses what is now readable
    for dub in set(old_store) | set(hidden):
        rows = hidden.get(dub, {})
        text = _render_store(list(rows.values()), held) if rows else None
        _write_if_changed(store.store_speakers_path(project, dub), text)
    return dataclasses.replace(table, stamp=_stamp(path))
