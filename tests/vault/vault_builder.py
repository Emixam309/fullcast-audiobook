"""The test work shared by the vault's tests: invented chapters, annotations, extracts, tokens.

Every fact, name, alias and voice key of a test carries a token that says its volume and its
chapter (``tok("vol03", "07", "a") == "Zq03c07a"``). The filtering guarantees are proven by
looking for these tokens in everything that comes out. The only tokens of a later volume
written on purpose into data of an earlier one are the **planted** tokens (``planted``), whose
marker starts with ``p``: the view and the output of the commands show none of them; the note
of ``vault show`` and the context pack, which the guard does not cover, show those and no
other.

A token may be the prefix of another (``tok(v, c, "a")`` of ``tok(v, c, "ab")``,
``planted(v, c, 1)`` of ``planted(v, c, 12)``): a test looks for a token with ``found_tokens``
or ``ahead``, never with ``in``. A volume is ``vol`` and two digits.
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import re
import sys
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from fullcast.project import Project, write_new_project
from fullcast.vault.merge import merge_volume, write_state
from fullcast.vault.store import extract_path, init_store
from plan_builder import narr, quote, write_chapter

_TAG = re.compile(r"[a-z][a-z0-9]*")
_TOKEN = re.compile(r"zq([0-9]+)c([0-9]+)([a-z](?:(?!zq[0-9])[a-z0-9])*)", re.IGNORECASE)
_VOLUME = re.compile(r"vol([0-9]{2})")
_CHAPTER = re.compile(r"[0-9]+")
_BOUNDARY = re.compile(r'^#?\s*read_up_to = "[^"]*"$', re.MULTILINE)


def _parts(volume: str, chapter: str) -> tuple[str, str]:
    match = _VOLUME.fullmatch(volume)
    if not match or not _CHAPTER.fullmatch(chapter):
        raise ValueError("expected a volume like vol03 (two digits) and a chapter like 07")
    return match.group(1), chapter


def _token(volume: str, chapter: str, tag: str) -> str:
    digits, chapter = _parts(volume, chapter)
    if not _TAG.fullmatch(tag) or re.search(r"zq[0-9]", tag):
        raise ValueError("a tag is lower-case letters and digits, starting with a letter")
    return f"Zq{digits}c{chapter}{tag}"


def tok(volume: str, chapter: str, tag: str) -> str:
    """A unique invented word, one token, that says its volume and chapter."""
    if tag.startswith("p"):
        raise ValueError("a tag that starts with p is kept for planted tokens")
    return _token(volume, chapter, tag)


def planted(volume: str, chapter: str, n: int) -> str:
    """A planted token: a name of a later volume, written on purpose in an earlier one."""
    return _token(volume, chapter, f"p{n}")


@dataclass(frozen=True)
class Plant:
    """Where a planted token is written: a fact of an extract, or a summary."""

    token: str
    kind: str  # "fact" or "summary"
    volume: str
    chapter: str | None  # None: the summary of a volume
    line: int | None  # line of the fact in its extract
    title: str | None  # title of the fact's section


@dataclass(frozen=True)
class Run:
    code: int
    out: str
    err: str


class Work:
    """An invented work in ``tmp_path``, with its chapters, annotations and extracts."""

    def __init__(
        self, tmp_path: Path, *, read_up_to: str | None = "vol02", language: str = "en"
    ) -> None:
        self.root = tmp_path / "work"
        write_new_project(self.root, title="Test Work", language=language)
        self.plants: list[Plant] = []
        self._kept: dict[str, dict[str, bool]] = {}
        self.boundary(read_up_to)

    @property
    def project(self) -> Project:
        """The project, loaded again at each reading."""
        return Project.load(self.root)

    # --- the text of the work -------------------------------------------------------------------

    def chapter(
        self,
        volume: str,
        chapter: str,
        text: str,
        *,
        voices: Sequence[str] = (),
        reviewed: str | None = None,
        annotated: bool = True,
        kept: bool = True,
        pov: str | None = None,
    ) -> None:
        """``text/<vol>/<CC>.txt`` and, if ``annotated``, a valid annotation: one narration
        segment that holds ``reviewed`` (else ``text``), then one quote segment per voice.
        ``pov``: the narration is told by that voice (a passage in the first person)."""
        _parts(volume, chapter)
        folder = self.root / "text" / volume
        folder.mkdir(parents=True, exist_ok=True)
        (folder / f"{chapter}.txt").write_text(text, encoding="utf-8")
        self._kept.setdefault(volume, {})[chapter] = kept
        self._write_chapters(volume)
        if annotated:
            told = {} if pov is None else {"voice": pov, "pov": pov}
            segments = [narr("0001", 1, reviewed if reviewed is not None else text, **told)]
            segments += [
                quote(f"{n + 2:04d}", n + 2, '"Yes."', voice=voice)
                for n, voice in enumerate(voices)
            ]
            write_chapter(self.project, *segments, volume=volume, chapter=chapter)

    def _write_chapters(self, volume: str) -> None:
        lines = ['source = "book.epub"']
        for chapter, kept in sorted(self._kept[volume].items(), key=lambda item: int(item[0])):
            lines += [
                "",
                "[[section]]",
                f'number = "{chapter}"',
                f'title = "Chapter {chapter}"',
                f"kept = {'true' if kept else 'false'}",
                'reason = "chapter"',
                f'file = "{chapter}.txt"',
            ]
        path = self.root / "text" / volume / "chapters.toml"
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")

    def comparison(self, volume: str, chapter: str | None, lang: str, text: str) -> None:
        """A comparison text: of a chapter, or of the whole volume (``chapter=None``)."""
        folder = self.root / "source" / volume
        folder.mkdir(parents=True, exist_ok=True)
        name = f"{lang}.txt" if chapter is None else f"{chapter}_{lang}.txt"
        (folder / name).write_text(text, encoding="utf-8")

    def cast(self, names: Mapping[str, Sequence[str]]) -> None:
        """``characters.json``: each name with its aliases, and a voice of the same name."""
        characters = [
            {"name": name, "aliases": list(aliases), "voices": name}
            for name, aliases in names.items()
        ]
        (self.root / "characters.json").write_text(
            json.dumps({"characters": characters}, ensure_ascii=False), encoding="utf-8"
        )

    def summary(
        self,
        volume: str,
        chapter: str | None,
        events: str,
        *,
        speakers: str = "",
        level: int = 2,
    ) -> None:
        """``annotations/<vol>/<CC>_summary.md``, or ``volume_summary.md`` (``chapter=None``)."""
        if level not in (1, 2, 3):
            raise ValueError("a summary heading has one to three #")
        folder = self.root / "annotations" / volume
        folder.mkdir(parents=True, exist_ok=True)
        name = "volume_summary.md" if chapter is None else f"{chapter}_summary.md"
        marks = "#" * level
        text = f"{marks} Events\n\n{events}\n\n{marks} Speakers\n\n{speakers}\n"
        (folder / name).write_text(text, encoding="utf-8")

    # --- the vault ------------------------------------------------------------------------------

    def init(self) -> None:
        init_store(self.project)

    def extract(self, volume: str, chapter: str, body: str, *, mode: str = "review") -> Path:
        """The working extract of a chapter, with its header."""
        path = extract_path(self.project, volume, chapter)
        path.parent.mkdir(parents=True, exist_ok=True)
        header = f'---\nformat: 1\nvolume: {volume}\nchapter: "{chapter}"\nmode: {mode}\n---\n'
        path.write_text(header + body, encoding="utf-8")
        return path

    def line_of(self, volume: str, chapter: str, word: str) -> int:
        """The number of the first line of the working extract that holds ``word`` whole: not
        inside a longer word, so a token never finds a token it is the prefix of."""
        text = extract_path(self.project, volume, chapter).read_text(encoding="utf-8")
        whole = re.compile(rf"(?<![^\W_]){re.escape(word)}(?![^\W_])")
        for number, line in enumerate(text.split("\n"), 1):
            if whole.search(line):
                return number
        raise ValueError("no line of the extract holds that word")

    def boundary(self, read_up_to: str | None) -> None:
        """Write ``read_up_to`` again; None takes it away."""
        config = self.root / "project.toml"
        text = config.read_text(encoding="utf-8")
        line = '# read_up_to = "vol03"' if read_up_to is None else f'read_up_to = "{read_up_to}"'
        text, count = _BOUNDARY.subn(line, text, count=1)
        if count != 1:
            raise ValueError("project.toml has no read_up_to line")
        config.write_text(text, encoding="utf-8")

    def run(self, *args: str) -> Run:
        """``fullcast <args> --project <root>``, its exit code and what it printed."""
        from fullcast.cli import main

        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = main([*args, "--project", str(self.root)])
            except SystemExit as exit_:
                code = exit_.code if isinstance(exit_.code, int) else 1
        return Run(code, out.getvalue(), err.getvalue())


def force_merged(work: Work, volume: str) -> None:
    """Make a volume "merged" by hand, without any check (a faulty store included): its working
    extracts, read on the disk, become its merged copies."""
    write_state(work.project, volume)


# --- the four-volume test store -----------------------------------------------------------------


def four_volumes(tmp_path: Path, *, read_up_to: str | None = "vol02", merged: bool = True) -> Work:
    """The test store of the vault: four annotated volumes (vol01, vol02, vol04, vol05) and
    vol03, which has a text and no annotation. Each name, alias, fact and voice key is a token
    of its volume and chapter; a late name that takes up a word of an earlier volume keeps the
    token of that volume. ``merged``: each annotated volume is merged in order, and a merge
    that refuses fails the test.

    What it holds:

    - vol01 ``nick`` (a nickname) is renamed in vol04 to its real name, which
      ``characters.json`` already lists as an alias; only vol04 takes the entity up. vol01
      ``stone`` is taken up by vol05 only, under the same title.
    - vol04 joins vol01 ``stra`` and vol02 ``lord`` (``same``); vol05 gives vol01 ``hero`` an
      alias, vol02 ``word``, that the text of vol02/02 already uses; vol01 ``hill`` (a place)
      has a homonym in vol05, a character that carries the precision; vol01 ``case`` and a
      vol05 term differ by case only.
    - vol01 ``desc`` speaks and has the point of view under the voice
      ``planted("vol04", "02", 3)``, named only in vol04/02, whose extract retitles the entity
      of that name (a ``rename``); the text of vol05/01 uses it too. The ``Speakers`` of the
      summaries of vol01 name that voice key.
    - vol01/03 has a voice that the text does not name (``unnamed:``); vol02/02 has a
      correction of review in its annotation, absent from its text; vol02/01 has a comparison
      text; vol01 and vol02 have a volume summary and a summary per chapter, with headings at
      levels 1, 2 and 3.
    - Three planted tokens, in ``Work.plants``, and no other token ahead: P1, a fact of vol02
      naming ``planted("vol05", "01", 1)``, a title of vol05; P2, the last fact of vol01
      ``ment`` before vol02, naming ``planted("vol04", "01", 2)``, a title of vol04 (vol02/01
      names ``ment``); P3, the Events of the summary of vol02/01, naming the voice key.
    """
    v1, v2, v3, v4, v5 = "vol01", "vol02", "vol03", "vol04", "vol05"
    work = Work(tmp_path, read_up_to=read_up_to)
    work.init()
    voice = planted(v4, "02", 3)  # P3: the voice key, a name taught by vol04/02
    harbour = planted(v5, "01", 1)  # P1: a title of vol05/01
    charter = planted(v4, "01", 2)  # P2: a title of vol04/01
    desc, hero, mentor = tok(v1, "01", "desc"), tok(v1, "01", "hero"), tok(v1, "01", "ment")
    nick, stone = tok(v1, "02", "nick"), tok(v1, "02", "stone")
    stranger, hill, case = tok(v1, "03", "stra"), tok(v1, "03", "hill"), tok(v1, "03", "case")
    flood, crowd = tok(v1, "03", "flood"), tok(v1, "03", "crowd")
    lord, origin = tok(v2, "01", "lord"), tok(v2, "01", "orig")
    ford, misspelt, word = tok(v2, "02", "ford"), tok(v2, "02", "frd"), tok(v2, "02", "word")
    real = tok(v4, "01", "real")
    work.cast({voice: [], nick: [real], hero: [], lord: []})

    # vol01
    work.chapter(
        v1,
        "01",
        f"{desc} watched the road at dawn. {hero} rode in front, and {mentor} followed them.",
        voices=(voice, hero),
        pov=voice,
    )
    work.extract(
        v1,
        "01",
        f"## {desc} | character\nvoice: {voice}\n"
        f"- identity: {tok(v1, '01', 'watch')} watches the road\n\n"
        f"## {hero} | character\n- identity: {tok(v1, '01', 'front')} rides in front\n\n"
        f"## {mentor} | character\n- identity: {tok(v1, '01', 'teach')} teaches the rider\n"
        f"- fact: {tok(v1, '01', 'maps')} the old maps name {charter}\n",
    )
    work.chapter(
        v1,
        "02",
        f"{desc} spoke with {nick} by the fire. The {stone} glowed.",
        voices=(voice, nick),
    )
    work.extract(
        v1,
        "02",
        f"## {desc} | character\n- status: {tok(v1, '02', 'tired')} is tired\n\n"
        f"## {nick} | character\n- identity: {tok(v1, '02', 'called')} goes by a nickname\n\n"
        f"## {stone} | term object\n- identity: {tok(v1, '02', 'glow')} a stone that glows\n",
    )
    work.chapter(
        v1,
        "03",
        f"{stranger} reached {hill} after the {flood}. A {case} was carved there. "
        "The crowd shouted.",
        voices=(crowd,),
    )
    work.extract(
        v1,
        "03",
        f"## {stranger} | character\n- identity: {tok(v1, '03', 'far')} comes from afar\n\n"
        f"## {hill} | place\n- identity: {tok(v1, '03', 'town')} a town on a hill\n\n"
        f"## {case} | term\n- identity: {tok(v1, '03', 'carve')} a carved word\n\n"
        f"## {flood} | event\n- identity: {tok(v1, '03', 'rose')} the water rose\n"
        f"- with > [[{stranger}]]\n\n"
        f"## @chapter\nunnamed: {crowd}\n- time: {tok(v1, '03', 'later')} three days later\n",
    )
    # vol02
    work.chapter(v2, "01", f"{mentor} met {lord} at the gate. Nobody spoke.", voices=(lord,))
    work.comparison(v2, "01", "ja", f"{origin} {lord}.")
    work.extract(
        v2,
        "01",
        f"## {mentor} | character\n\n"
        f"## {lord} | character\naliases: {origin}\n"
        f"- identity: {tok(v2, '01', 'gate')} keeps the gate\n"
        f"- fact: {tok(v2, '01', 'rumour')} rumours speak of {harbour}\n",
    )
    work.chapter(
        v2,
        "02",
        f"They crossed at {misspelt}. People say {word} often.",
        reviewed=f"They crossed at {ford}. People say {word} often.",
    )
    work.extract(v2, "02", f"## {ford} | place\n- identity: {tok(v2, '02', 'cross')} a ford\n")
    # vol03: a text, no annotation
    work.chapter(v3, "01", f"Text {tok(v3, '01', 't')}.", annotated=False)
    # vol04
    work.chapter(v4, "01", f"{real}, once called {nick}, found the {charter} under a stone.")
    work.extract(
        v4,
        "01",
        f"## {real} | character\n- identity: {tok(v4, '01', 'true')} gives the true name\n\n"
        f"## {charter} | term\n- identity: {tok(v4, '01', 'chart')} an old charter\n\n"
        f"## @identity\n- rename: [[{nick}]] > [[{real}]]\n",
    )
    work.chapter(
        v4,
        "02",
        f"{voice} said the name at last. {lord} nodded: the {stranger} had been {lord}.",
        voices=(voice,),
    )
    work.extract(
        v4,
        "02",
        f"## {voice} | character\n- identity: {tok(v4, '02', 'named')} gives a name\n\n"
        f"## {lord} | character\n- identity: {tok(v4, '02', 'same')} was the stranger\n\n"
        f"## @identity\n- rename: [[{desc}]] > [[{voice}]]\n"
        f"- same: [[{stranger}]] = [[{lord}]]\n",
    )
    # vol05
    lower, man = case.lower(), tok(v5, "01", "man")
    work.chapter(
        v5,
        "01",
        f"{voice} sailed to {harbour}. The {stone} shone again. {hero}, whom some call "
        f"{word}, smiled. A man of {hill} came, and a {lower} was heard.",
    )
    work.extract(
        v5,
        "01",
        f"## {harbour} | place\n- identity: {tok(v5, '01', 'far')} a far harbour\n\n"
        f"## {stone} | term object\n- status: {tok(v5, '01', 'shine')} shines again\n\n"
        f"## {hero} | character\naliases: {word}\n"
        f"- status: {tok(v5, '01', 'older')} is older\n\n"
        f"## {hill} ({man}) | character\n- identity: {tok(v5, '01', 'hills')} from the hills\n\n"
        f"## {lower} | term\n- identity: {tok(v5, '01', 'new')} a new word\n",
    )
    isle = tok(v5, "02", "isle")
    work.chapter(v5, "02", f"The ship left {isle}.")
    work.extract(v5, "02", f"## {isle} | place\n- identity: {tok(v5, '02', 'green')} green\n")

    # summaries of vol01 and vol02
    work.summary(
        v1, None, f"{tok(v1, '01', 'journey')} begins.", speakers=f"- {voice}\n- {nick}", level=1
    )
    work.summary(v1, "01", f"{tok(v1, '01', 'dawn')} at dawn.", speakers=f"- {voice}\n- {hero}")
    work.summary(
        v1, "02", f"{tok(v1, '02', 'fire')} by the fire.", speakers=f"- {voice}\n- {nick}", level=3
    )
    work.summary(v1, "03", f"{tok(v1, '03', 'water')} the water rises.", speakers=f"- {crowd}")
    work.summary(v2, None, f"{tok(v2, '01', 'arrive')} at the gate.", speakers=f"- {lord}", level=3)
    work.summary(
        v2, "01", f"{tok(v2, '01', 'memory')} {voice} is remembered.", speakers=f"- {lord}", level=1
    )
    work.summary(v2, "02", f"{tok(v2, '02', 'river')} the river is crossed.")

    work.plants = [
        Plant(harbour, "fact", v2, "01", work.line_of(v2, "01", harbour), lord),
        Plant(charter, "fact", v1, "01", work.line_of(v1, "01", charter), mentor),
        Plant(voice, "summary", v2, "01", None, None),
    ]
    if merged:
        for volume in (v1, v2, v4, v5):
            report = merge_volume(work.project, volume)
            if not report.merged:
                lines = [problem.render() for problem in report.problems]
                raise AssertionError(f"the test store did not merge {volume}: {lines}")
    return work


# --- what came out ------------------------------------------------------------------------------


def _files(folder: Path) -> list[Path]:
    if not folder.is_dir():
        return []
    return sorted((p for p in folder.rglob("*") if p.is_file()), key=lambda p: p.as_posix())


def view_dump(work: Work) -> str:
    """The relative path and the content of every file of ``vault/``."""
    folder = work.root / "vault"
    blocks = []
    for path in _files(folder):
        text = path.read_bytes().decode("utf-8", errors="replace")
        blocks.append(f"== {path.relative_to(folder).as_posix()}\n{text}")
    return "\n".join(blocks)


def path_dump(work: Work, *folders: str) -> str:
    """The relative paths of every file of the given folders (``vault-store`` and ``build``)."""
    lines = []
    for name in folders or ("vault-store", "build"):
        lines += [p.relative_to(work.root).as_posix() for p in _files(work.root / name)]
    return "\n".join(lines)


def found_tokens(*texts: str) -> set[tuple[str, str, str]]:
    """The test tokens in these texts, planted or not, case aside: (volume, chapter, tag)."""
    return {
        (f"vol{m.group(1)}", m.group(2), m.group(3).lower())
        for text in texts
        for m in _TOKEN.finditer(text)
    }


def ahead(volumes: Iterable[str], *texts: str) -> set[str]:
    """The tokens of these volumes in these texts, planted or not, as ``tok`` writes them."""
    wanted = set(volumes)
    return {
        _token(volume, chapter, tag)
        for volume, chapter, tag in found_tokens(*texts)
        if volume in wanted
    }


def assert_absent(volumes: Iterable[str], *texts: str) -> None:
    """No token of these volumes, planted ones included."""
    left = ahead(volumes, *texts)
    assert not left, f"tokens that should not be there: {sorted(left)}"


def assert_only_planted(volumes: Iterable[str], expected: Iterable[str], *texts: str) -> None:
    """Exactly the expected planted tokens of these volumes, and no other."""
    found, wanted = ahead(volumes, *texts), set(expected)
    assert found == wanted, f"missing: {sorted(wanted - found)}; extra: {sorted(found - wanted)}"


# --- R2: the spy of what is opened --------------------------------------------------------------

_WATCHED = ("open", "os.listdir", "os.scandir")
_SPIES: list[list[str]] = []


def _audit(event: str, args: tuple[object, ...]) -> None:
    if _SPIES and event in _WATCHED and args:
        target = args[0]
        if isinstance(target, (str, bytes, os.PathLike)):
            _SPIES[-1].append(os.fsdecode(target))


sys.addaudithook(_audit)  # an audit hook is never removed: it only records while a spy is on


class OpenSpy:
    """Every path opened or listed while it is on (``open``, ``os.listdir``, ``os.scandir``)."""

    def __init__(self) -> None:
        self.paths: list[str] = []

    def __enter__(self) -> OpenSpy:
        _SPIES.append(self.paths)
        return self

    def __exit__(self, *exc: object) -> None:
        _SPIES.pop()

    def touching(self, volumes: set[str]) -> list[str]:
        """The paths with a part named after one of these volumes: the volume itself, or the
        volume followed by anything but a digit (``vol03.json``, ``VOL03_notes``)."""
        names = [v.casefold() for v in volumes]
        return [p for p in self.paths if any(_names(part, names) for part in Path(p).parts)]


def _names(part: str, volumes: list[str]) -> bool:
    part = part.casefold()
    return any(part.startswith(v) and not part[len(v) : len(v) + 1].isdigit() for v in volumes)


def spoil(folder: Path) -> None:
    """Every file of the folder made unreadable to the reader: garbage, and no rights. It
    destroys: only ever on a test's own work."""
    for path in sorted(folder.rglob("*"), reverse=True):
        if path.is_file():
            path.write_bytes(b"\xff\xfe\x00 not a file of the work \x00")
            path.chmod(0)
        elif path.is_dir():
            path.chmod(0)
    folder.chmod(0)


def restore(path: Path) -> None:
    """Rights given back, top down, so that the folder can be removed."""
    if not path.exists():
        return
    if path.is_dir():
        path.chmod(0o700)
        for child in path.iterdir():
            restore(child)
    else:
        path.chmod(0o600)
