"""Checks before generation: everything that would waste a night of GPU time, at once.

``check_volume(project, volume)`` gathers, for every chapter of the volume:

- validation of the annotation against its text (errors and warnings of ``validate``), and
  chapters without an annotation or without a text (errors);
- attribution checks (``attributions``), when the language has speech tag rules;
- lexicon checks (``lexicon_checks``), and faulty lines of lexicon.tsv (errors);
- the voice needs of ``fullcast cast check`` (errors).

Warnings of the seven checks of ``accepted.ACCEPTABLE`` can be settled in
``checks_accepted.tsv``. One broken file never hides the findings of the others: it becomes
an error and the other checks still run.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import PurePath

from fullcast.annotation.accepted import load_accepted, unused_finding
from fullcast.annotation.attributions import attribution_findings, learn_genders
from fullcast.annotation.findings import Finding
from fullcast.annotation.lexicon_checks import LexiconChecker
from fullcast.annotation.model import Annotation, load_annotation
from fullcast.annotation.validate import validate
from fullcast.casting.characters import CHARACTERS_FILE, Characters
from fullcast.casting.commands import check_volume_cast, describe_need
from fullcast.languages import get_language, project_language
from fullcast.project import Project
from fullcast.spoilers import FullcastError
from fullcast.text.chapters import CHAPTERS_FILE, excluded_annotations, volume_chapters
from fullcast.text.lexicon import LEXICON_FILE, Lexicon


@dataclass
class Report:
    """``errors`` block generation; ``warnings`` are for a person to judge. ``accepted``:
    warnings settled in checks_accepted.tsv (counted, not listed); ``used``: the line numbers
    of that file which settled one; ``skipped``: checks that did not run, and why."""

    volume: str
    errors: list[Finding] = field(default_factory=list)
    warnings: list[Finding] = field(default_factory=list)
    accepted: int = 0
    used: set[int] = field(default_factory=set)
    skipped: list[str] = field(default_factory=list)
    # chapters of the volume, and the chapters each acceptable check really ran on: a line of
    # checks_accepted.tsv is called unused only where its check ran
    chapters: set[str] = field(default_factory=set)
    ran: dict[str, set[str]] = field(default_factory=dict)
    # False when chapters.toml could not be read: which chapters exist is then unknown
    chapters_known: bool = True
    # what ``fullcast cast check`` says about the reference recordings the volume uses
    # (problems, warnings): counted here, listed there; None when it could not be read
    references: tuple[int, int] | None = None

    def add(self, finding: Finding) -> None:
        (self.errors if finding.severity == "error" else self.warnings).append(finding)

    def mark_ran(self, chapter: str, *checks: str) -> None:
        for check in checks:
            self.ran.setdefault(check, set()).add(chapter)

    def ran_on(self, check: str, chapter: int) -> bool:
        return any(int(c) == chapter for c in self.ran.get(check, ()) if c.isdigit())

    def ran_everywhere(self, check: str) -> bool:
        return self.chapters_known and self.chapters <= self.ran.get(check, set())


def _failure(project: Project, volume: str | None, check: str, where: str, error) -> Finding:
    """An exception turned into an error finding; its text rendered safely for its volume."""
    if isinstance(error, FullcastError):
        if error.project is None:
            error.project, error.volume = project, volume
        message = error.render()
    else:
        message = type(error).__name__
    return Finding(check, "error", where, message)


def _load_chapters(project: Project, volume: str, report: Report) -> list[Annotation]:
    """Annotations of the volume, each validated against its text; failures are errors."""
    voices = None
    annotations: list[Annotation] = []
    try:
        characters = Characters.load(project)
        if (project.root / CHARACTERS_FILE).is_file():
            voices = set(characters.characters)
    except FullcastError as error:
        report.add(_failure(project, None, "characters_file", CHARACTERS_FILE, error))
    try:
        names = volume_chapters(project, volume, checking=True)
    except FullcastError as error:
        report.add(_failure(project, volume, "chapters_file", CHAPTERS_FILE, error))
        report.chapters_known = False
        return []
    report.chapters = set(names)
    for name in excluded_annotations(project, volume):
        report.add(
            Finding(
                "not_kept",
                "warning",
                name,
                f"annotated, but kept = false in {CHAPTERS_FILE}: never planned nor read; its "
                "takes and assembled chapter stay in build/, unused, and the next m4b leaves it "
                "out",
                None,
                name,
            )
        )
    if not names:
        report.add(Finding("no_chapter", "error", volume, "no chapter text or annotation"))
    for name in names:
        text_path = project.text_dir / volume / f"{name}.txt"
        path = project.annotations_dir / volume / f"{name}.json"
        if not path.is_file():
            report.add(Finding("not_annotated", "error", name, "chapter not annotated", None, name))
            continue
        try:
            annotation = load_annotation(path)
        except Exception as error:  # noqa: BLE001 - one chapter never stops the others
            report.add(_failure(project, volume, "unreadable", name, error))
            continue
        if annotation.language != project.language:
            report.add(
                Finding(
                    "language",
                    "error",
                    name,
                    "annotation language differs from project",
                    chapter=name,
                )
            )
        annotations.append(annotation)
        if not text_path.is_file():
            report.add(Finding("no_text", "error", name, "annotation without its chapter text"))
            continue
        try:
            source = text_path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as error:
            report.add(_failure(project, volume, "unreadable", name, error))
            continue
        for issue in validate(annotation, source, voices=voices):
            if issue.severity == "info":
                continue
            where = f"{name}/{issue.id}" if issue.id else name
            report.add(
                Finding(issue.code, issue.severity, where, issue.message, issue.details, name)
            )
    return annotations


def _other_volumes(project: Project, volume: str, own: list[Annotation]) -> dict[str, list]:
    """Annotations of every volume, for learning genders; unreadable files are skipped here
    (each is reported when its own volume is checked)."""
    found: dict[str, list[Annotation]] = {volume: own}
    for name in project.volumes():
        if name == volume:
            continue
        folder = project.annotations_dir / name
        found[name] = []
        try:
            chapters = volume_chapters(project, name)
        except FullcastError:
            continue
        for chapter in chapters:
            path = folder / f"{chapter}.json"
            try:
                found[name].append(load_annotation(path))
            except Exception:  # noqa: BLE001 - reported when its own volume is checked
                continue
    return found


def _attributions(project: Project, volume: str, annotations, report: Report) -> None:
    language = get_language(project.language)
    rules = language.speech_tags
    if rules is None:
        report.skipped.append(
            f"attribution checks: language {language.code} has no speech tag rules"
        )
        return
    try:
        characters = Characters.load(project)
        valid = True
    except FullcastError:
        characters = Characters()  # already reported by the validation step
        valid = False  # findings made without the characters prove nothing either way
    if characters.narrator is None:
        report.skipped.append(
            "first-person tags: no narrator character in characters.json (a book told in the "
            "third person, or by a teller who is no character), so they are judged inside pov "
            "passages only; nothing else depends on it"
        )
    every = _other_volumes(project, volume, annotations)
    readable = [
        a for name, items in every.items() if not project.is_restricted(name) for a in items
    ]
    genders = learn_genders([a for items in every.values() for a in items], characters, rules)
    # a volume past read_up_to is judged on everything known (nothing of it is shown anyway)
    visible = (
        genders if project.is_restricted(volume) else learn_genders(readable, characters, rules)
    )
    known = None
    if project.read_up_to is not None:
        known = {s.voice for a in readable for s in a.segments if s.voice}
    for annotation in annotations:
        found = attribution_findings(annotation, characters, rules, genders, visible, known)
        for finding in found:
            report.add(finding)
        if not valid:
            continue
        report.mark_ran(annotation.chapter, "name", "gender", "agreement")
        if characters.narrator is not None:  # otherwise judged inside pov passages only
            report.mark_ran(annotation.chapter, "first_person")


def _lexicon(project: Project, volume: str, annotations, report: Report) -> None:
    try:
        lexicon = Lexicon.load(project)
    except FullcastError as error:
        # lexicon.tsv, or the respelling table of the project's language
        where = getattr(error, "params", {}).get("path")
        where = where.name if isinstance(where, PurePath) else LEXICON_FILE
        report.add(_failure(project, None, "lexicon_file", where, error))
        return
    from fullcast.engine.speech import unmatched

    language = project_language(project)
    for annotation in annotations:
        for segment in annotation.segments:
            if segment.pronounce and not segment.ignore:
                for written in unmatched(segment, lexicon, language):
                    report.add(
                        Finding(
                            "pronounce",
                            "warning",
                            f"{annotation.chapter}/{segment.id}",
                            "pronounce matches neither written nor prepared text",
                            written,
                            annotation.chapter,
                        )
                    )
    if not lexicon.rules:
        report.skipped.append("lexicon checks: lexicon.tsv has no rule")
        return
    if language.elision_rules is None:
        report.skipped.append(f"elision check: language {language.code} has no elision rules")
    checker = LexiconChecker(lexicon, language)
    for annotation in annotations:
        for finding in checker.findings(annotation):
            report.add(finding)
        report.mark_ran(annotation.chapter, "variant", "capitals")
        if language.elision_rules is not None:
            report.mark_ran(annotation.chapter, "elision")
    for file, line, seconds in checker.slow_rules():
        where = f"{file} line {line}"
        report.add(
            Finding(
                "lexicon_slow",
                "warning",
                where,
                f"{where} took {seconds:.1f} s on this volume: start it with plain words or "
                "\\b, and avoid a repetition inside a repetition (skills/reference/checks.md)",
            )
        )


def _cast(project: Project, volume: str, annotations, report: Report) -> None:
    if not annotations:
        return
    try:
        result = check_volume_cast(project, volume, annotations)
    except FullcastError as error:
        report.add(_failure(project, volume, "cast_file", "cast.json", error))
        return
    for need in result.needs:
        where = ", ".join(need.segment_ids)
        message = f"{need.count} line(s) cannot be cast"
        report.add(Finding(f"cast_{need.kind}", "error", where, message, describe_need(need)))
    if result.strays:
        message = f"{len(result.strays)} exception block(s) for a volume with no text"
        report.add(Finding("cast_stray_block", "warning", "cast.json", message))
    from fullcast.casting.cast import Cast
    from fullcast.casting.ref_check import reference_findings

    try:
        found = reference_findings(project, annotations, Cast.load(project, volume))
    except FullcastError:
        return  # told by the cast's own checks above
    problems = sum(1 for f in found if f.level == "error")
    report.references = (problems, len(found) - problems)


def _retakes(project: Project, volume: str, report: Report) -> None:
    """Retake entries that no take uses any more: a note (counts only), never dropped."""
    from fullcast.engine.commands import plan_volume, unused_retakes
    from fullcast.engine.retakes import Retakes, unused_note

    if not Retakes.path_for(project, volume).is_file():
        return
    try:
        unused = unused_retakes(project, volume, plan_volume(project, volume))
    except Exception:  # noqa: BLE001 - the plan's own problems are reported by other checks
        report.skipped.append("retakes: not checked, the volume cannot be planned")
        return
    if unused:
        report.skipped.append(unused_note(volume, unused))


def _settle(project: Project, volume: str, report: Report) -> None:
    lines, faults = load_accepted(project)
    for fault in faults:
        report.add(fault)
    kept: list[Finding] = []
    for finding in report.warnings:
        line = next((a for a in lines if finding.key and a.settles(finding, volume)), None)
        if line is None:
            kept.append(finding)
        else:
            report.accepted += 1
            report.used.add(line.line)
    report.warnings = kept
    for line in lines:
        if line.in_volume(volume) and line.line not in report.used and report.chapters_known:
            # a check that did not run there (faulty lexicon, chapter not loaded, language
            # without the rules) proves nothing: the line may still be right
            exists = any(int(c) == line.chapter for c in report.chapters if c.isdigit())
            if not exists or report.ran_on(line.check, line.chapter or 0):
                report.add(unused_finding(line))


def check_volume(project: Project, volume: str) -> Report:
    """Every check of ``volume`` before generation; see the module docstring."""
    project.volume_settings(volume)  # validates the name
    report = Report(volume)
    annotations = _load_chapters(project, volume, report)
    _attributions(project, volume, annotations, report)
    _lexicon(project, volume, annotations, report)
    _cast(project, volume, annotations, report)
    _retakes(project, volume, report)
    _settle(project, volume, report)
    return report
