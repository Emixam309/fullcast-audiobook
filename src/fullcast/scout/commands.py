"""``fullcast scout speakers``: who speaks in the prepared media items of a dub, and the lines of
``media/speakers.tsv`` that tie them to voices (skills/reference/media.md, "Speakers").

Everything said of a named speaker is computed on the readable media items only; a speaker seen
only in hidden media items enters the table under its id and shows on screen only in an anonymous
total. ``--volume`` computes the same table on the media items admitted for a volume and writes it
under ``build/private/``: the screen keeps counts and a path. ``--set`` and ``--add`` never print
what they write.
"""

from __future__ import annotations

import argparse
import dataclasses
import re
import sys
from collections import Counter
from datetime import date
from pathlib import Path
from typing import Any

from fullcast.casting import prepare
from fullcast.events import EventLog
from fullcast.media import paths
from fullcast.media.boundary import admitted_refs, readable_refs
from fullcast.media.config import MediaConfig, MediaItemRef, load_config
from fullcast.project import Project
from fullcast.scout import candidates, census, clips, groups, proposals, rows, store
from fullcast.scout import dataset as scout_dataset
from fullcast.scout import draft as scout_draft
from fullcast.scout import emotion as scout_emotion
from fullcast.scout import recordings as scout_recordings
from fullcast.scout import table as scout_table
from fullcast.scout.errors import ScoutError
from fullcast.scout.speakers import (
    ALIAS_SEPARATOR,
    COLUMNS,
    Row,
    Table,
    is_hidden,
    load_table,
    parse_ranges,
    save_table,
    within,
)
from fullcast.spoilers import Label, atomic_write_text

SETTABLE = tuple(name for name in COLUMNS if name not in ("id", "dub"))
SPEAKERS_DIR = "speakers"
_VOLUME = re.compile(r"vol\d{2}")
# warnings of scout table that cast add-many turns into a refusal of the reference, every time
ADD_MANY_REFUSES = ("last_part_no_sentence_end",)


def start(args: argparse.Namespace) -> tuple[Project, MediaConfig]:
    """Load the work, settle the hidden store (its report: counts and ids), load the config."""
    project = Project.load(args.project) if args.project else Project.find()
    for line in store.report(store.reconcile(project)):
        print(line)
    return project, load_config(project)


def _shown(project: Project) -> set[str] | None:
    from fullcast.casting.commands import shown_voices

    return shown_voices(project)


def _showable(project: Project) -> set[str] | None:
    from fullcast.casting.commands import showable_voices

    return showable_voices(project)


def _volume(value: str | None) -> str | None:
    if value is not None and not _VOLUME.fullmatch(value):
        raise ScoutError("a volume is written volNN, such as vol03", code="volume")
    return value


def _set(table: Table, words: list[str]) -> tuple[Table, str]:
    """``ID COLUMN=VALUE...`` applied to the line of that id."""
    ident, pairs = words[0], words[1:]
    row = table.row(ident)
    if not pairs:
        raise ScoutError("--set takes a line's id, then COLUMN=VALUE pairs", code="column")
    values: dict[str, Any] = {}
    for pair in pairs:
        column, equal, value = pair.partition("=")
        column = column.strip()
        if not equal or column not in SETTABLE:
            raise ScoutError(
                "--set writes COLUMN=VALUE, the column among: " + ", ".join(SETTABLE),
                {"column": column},
                code="column",
            )
        if column == "aliases":
            values[column] = tuple(a.strip() for a in value.split(ALIAS_SEPARATOR) if a.strip())
        else:
            values[column] = value.strip()
    return table.with_row(dataclasses.replace(row, **values)), ident


def _place(project: Project, config: MediaConfig, table: Table, ident: str) -> str:
    if is_hidden(project, config, table, table.row(ident), _shown(project)):
        return "written to media-store/ (hidden line)"
    return "written to media/speakers.tsv"


def _media_items_text(count: census.SpeakerCount) -> str:
    return ",".join(str(ref) for ref in count.media_items)


def _line_of(table: Table, dub: str, speaker: str) -> str:
    rows = [row for row in table.find(dub, speaker) if not row.volume]
    return rows[0].id if rows else "-"


def _write_private(
    project: Project, table: Table, dub: str, volume: str, counts: list[census.SpeakerCount]
):
    header = ("id", "speaker", "cues", "seconds", "shared", "media_items", "near")
    lines = ["\t".join(header)]
    for c in counts:
        cells = (
            _line_of(table, dub, c.speaker), c.speaker, str(c.cues), f"{c.seconds:.1f}",
            str(c.shared), _media_items_text(c), ALIAS_SEPARATOR.join(c.near),
        )  # fmt: skip
        lines.append("\t".join(cell.replace("\t", " ") for cell in cells))
    path = paths.private_media_dir(project) / SPEAKERS_DIR / f"{dub}-{volume}.tsv"
    atomic_write_text(path, "\n".join(lines) + "\n")
    return path


def _print_counts(table: Table, dub: str, counts: list[census.SpeakerCount]) -> None:
    for c in counts:
        near = f", near: {', '.join(c.near)}" if c.near else ""
        print(
            f"  {_line_of(table, dub, c.speaker)}  {c.speaker}: {c.cues} line(s), "
            f"{c.seconds:.1f} s, {c.shared} shared, in {_media_items_text(c)}{near}"
        )


def _run_speakers(args: argparse.Namespace) -> int:
    project, config = start(args)
    dub = args.dub
    if dub not in config.dubs():
        raise ScoutError(
            "no source of that dub group in media/media.toml", {"dub": dub}, code="dub"
        )
    volume = _volume(args.volume)
    if args.add is not None and volume is None:
        raise ScoutError("--add creates a line for one volume: give --volume", code="volume")
    table = load_table(project)
    table = census.sync_rows(project, config, table, dub)
    done = ""
    if args.set:
        table, ident = _set(table, args.set)
        done = ident
    if args.add is not None:
        done = f"spk-{store.next_number(project, 'spk'):04d}"
        table = table.with_row(Row(id=done, dub=dub, speaker=args.add.strip(), volume=volume))
    table = save_table(project, config, table, expect=table.stamp)
    census.write_names(project, table, dub)
    if args.set:  # a decision on a group: its centre is kept at once, out of build/
        groups.save_centres(project, config, table, dub, groups.read_groups(project, dub))
    if done:
        print(f"{done}: {_place(project, config, table, done)}")
    elif volume is not None:
        counts = census.count_speakers(
            project, config, dub, admitted_refs(project, config, volume, dub)
        )
        path = _write_private(project, table, dub, volume, counts)
        lines = sum(c.cues for c in counts)
        print(f"{len(counts)} speaker(s), {lines} line(s) for {volume}: {path}")
        admitted = admitted_refs(project, config, volume, dub)
        found = [
            signal
            for row in _measured(table, dub)
            for signal in rows.signals(project, config, table, row, admitted)
        ]
        if found:
            signals_path = _write_signals(project, dub, volume, found)
            print(f"{len(found)} signal(s) for {volume}: {signals_path}")
    else:
        counts = census.count_speakers(project, config, dub, readable_refs(project, config, dub))
        print(f"{dub}: {len(counts)} speaker(s) in the media items read")
        _print_counts(table, dub, counts)
        speakers, lines = census.hidden_totals(project, config, dub)
        if speakers:
            print(f"{speakers} more speaker(s), {lines} line(s) in media items not read yet")
        _print_signals(project, config, table, dub)
    print(f"next: fill the voice of each line: fullcast scout speakers {dub} --set ID voice=VOICE")
    return 0


# -- signals -----------------------------------------------------------------------------------

SIGNAL_TEXT = {
    "actor_change": "the voice moves away from the line's in {ref} ({value:.2f}): another "
    "actor? declare another dub group or a range of media items",
    "timbre_only_suggested": "{share:.0%} of its clips do not agree with their text or "
    "language: timbre only?",
}


def _measured(table: Table, dub: str) -> list[Row]:
    return [r for r in table.of_dub(dub) if not r.volume and r.use == "yes" and not r.same_as]


def _signal_line(signal: rows.Signal) -> str:
    text = SIGNAL_TEXT[signal.kind].format(ref=signal.ref, value=signal.value, share=signal.value)
    return f"  {signal.row}: {text}"


def _print_signals(project: Project, config: MediaConfig, table: Table, dub: str) -> None:
    """The signals of the readable lines, computed on the readable media items only."""
    readable = readable_refs(project, config, dub)
    shown = _shown(project)
    for row in _measured(table, dub):
        if is_hidden(project, config, table, row, shown):
            continue
        for signal in rows.signals(project, config, table, row, readable):
            print(_signal_line(signal))


def _write_signals(project: Project, dub: str, volume: str, found: list[rows.Signal]):
    lines = ["row\tkind\tmedia_item\tvalue"]
    lines += [f"{s.row}\t{s.kind}\t{s.ref or ''}\t{s.value}" for s in found]
    path = paths.private_media_dir(project) / SPEAKERS_DIR / f"{dub}-{volume}-signals.tsv"
    atomic_write_text(path, "\n".join(lines) + "\n")
    return path


# -- clips -------------------------------------------------------------------------------------


def _chosen_rows(project: Project, config: MediaConfig, table: Table, args) -> list[Row]:
    """The general lines, ``use = yes``, chosen by ``--all``, ``--voice`` or ``--speaker``."""
    general = _measured(table, args.dub)
    if args.all:
        return general
    if args.voice is not None:
        found = [r for r in general if r.voice == args.voice]
        if not found:
            raise ScoutError("no line of that voice in media/speakers.tsv", code="voice")
        return found
    shown = _shown(project)
    readable = [r for r in general if not is_hidden(project, config, table, r, shown)]
    chosen: list[Row] = []
    for name in args.speaker:
        by_id = [r for r in general if r.id == name.strip()]
        by_name = [r for r in table.find(args.dub, name) if r in readable]
        found = by_id or by_name
        if not found:
            raise ScoutError(
                "no line of that speaker in the media items read: give a line's id, or a speaker "
                "among those in the details",
                {"readable": ", ".join(r.speaker for r in readable)},
                code="speaker",
                volume="vol00",
                project=project,
            )
        chosen += [r for r in found if r not in chosen]
    return chosen


def _chosen_refs(config: MediaConfig, dub: str, text: str | None) -> list[MediaItemRef] | None:
    if text is None:
        return None
    ranges = parse_ranges(text)
    return [ref for ref in config.refs(dub) if within(ranges, ref)]


def _run_clips(args: argparse.Namespace) -> int:
    project, config = start(args)
    dub = args.dub
    if dub not in config.dubs():
        raise ScoutError(
            "no source of that dub group in media/media.toml", {"dub": dub}, code="dub"
        )
    table = load_table(project)
    chosen = _chosen_rows(project, config, table, args)
    refs = _chosen_refs(config, dub, args.media_items)
    session = prepare.default_session()
    outcome = clips.make_clips(project, config, table, chosen, refs, session=session)
    rows.measure_rows(project, config, table, chosen, session=session)
    print(
        f"{dub}: {len(chosen)} line(s): {outcome.made} clip(s) cut, {outcome.kept} kept, "
        f"{outcome.empty} line(s) with no word heard, {outcome.errors} error(s)"
    )
    EventLog(project).emit(
        "scout_clips",
        dub=Label(dub),
        clips=outcome.kept,
        made=outcome.made,
        errors=outcome.errors,
    )
    print(f"next: read the signals of each line: fullcast scout speakers {dub}")
    return 1 if outcome.errors else 0


# -- groups ------------------------------------------------------------------------------------


def _run_groups(args: argparse.Namespace) -> int:
    project, config = start(args)
    dub = args.dub
    if dub not in config.dubs():
        raise ScoutError(
            "no source of that dub group in media/media.toml", {"dub": dub}, code="dub"
        )
    table = load_table(project)
    outcome = groups.run_groups(project, config, table, dub, session=prepare.default_session())
    table = load_table(project)
    readable = {str(ref) for ref in readable_refs(project, config, dub)}
    found = [g for g in groups.read_groups(project, dub) if table.row(g.id).use == "yes"]
    print(
        f"{dub}: {outcome.groups} group(s): {outcome.new} new, {outcome.kept} kept, "
        f"{outcome.doubtful} to listen again, {outcome.split} split"
    )
    if outcome.left_out:
        print(f"{outcome.left_out} unit(s) too short or too far from every group: left out")
    hidden = 0
    for group in found:
        if not any(media_item in readable for media_item in group.media_items):
            hidden += 1  # counts only: nothing of a group heard in no media item read
            continue
        again = ", to listen again" if table.row(group.id).recheck == "yes" else ""
        read = groups.readable_counts(project, group, readable)
        print(
            f"  {group.id}: {read.clips} clip(s), {read.seconds:.1f} s, in "
            f"{read.media_items} media item(s) read, {len(group.representatives)} to listen{again}"
        )
    if hidden:
        print(f"{hidden} more group(s) in media items not read yet")
    print(f"listen: {groups.listen_dir(project, dub)}")
    print(f"next: name a group: fullcast scout speakers {dub} --set GROUP label=NAME")
    return 0


# -- emotion ---------------------------------------------------------------------------------

NO_EMOTION_MODEL = (
    "no emotion model in this engine image: the relative register stays the sorting key of "
    "scout candidates --key; to have one, rebuild the engine image (docs/developing/engine.md, "
    "section 4)"
)


def _run_emotion(args: argparse.Namespace) -> int:
    project, config = start(args)
    dub = args.dub
    if dub not in config.dubs():
        raise ScoutError(
            "no source of that dub group in media/media.toml", {"dub": dub}, code="dub"
        )
    refs = _chosen_refs(config, dub, args.media_items)
    outcome = scout_emotion.score_clips(
        project, config, dub, refs, session=prepare.default_session()
    )
    if not outcome.available:
        print(NO_EMOTION_MODEL)
        return 0
    print(f"{dub}: {outcome.scored} clip(s) scored, {outcome.errors} error(s)")
    print("next: sort the clips of a voice by a key: fullcast scout candidates VOICE --key KEY")
    return 1 if outcome.errors else 0


# -- recordings --------------------------------------------------------------------------------


def _run_recordings(args: argparse.Namespace) -> int:
    """Ids, codes and numbers only, hidden media items included, as ``media status``."""
    project, config = start(args)
    outcome = scout_recordings.run_recordings(
        project, config, args.source, session=prepare.default_session()
    )
    for line in scout_recordings.render(args.source, outcome):
        print(line)
    return 1 if outcome.errors else 0


# -- candidates --------------------------------------------------------------------------------


def _hidden_text(listing: candidates.Listing) -> str:
    if not listing.hidden_by_flag:
        return ""
    counts = ", ".join(f"{flag} {count}" for flag, count in listing.hidden_by_flag.items())
    return f"; set aside by flag: {counts} (--all shows them)"


def _run_candidates(args: argparse.Namespace) -> int:
    project, config = start(args)
    volume = _volume(args.volume)
    table = load_table(project)
    listing = candidates.candidates(
        project, config, table, args.voice, volume=volume, key=args.key, level=args.level,
        show_all=args.all, recording=args.recording,
    )  # fmt: skip
    aside = listing.selection.aside_line()
    counts = f"{len(listing.items)} of {listing.total} clip(s)"
    path = candidates.write_listing(project, listing, args.voice, volume)
    if path is not None:
        print(f"{counts} for {volume}{_hidden_text(listing)}: {path}")
        if aside:
            print(aside)
        return 0
    for line in candidates.render(listing):
        print(line)
    print(f"{counts}{_hidden_text(listing)}")
    if aside:
        print(aside)
    return 0


# -- table -------------------------------------------------------------------------------------


def _counts(findings: list) -> str:
    return ", ".join(f"{code} {n}" for code, n in Counter(f.code for f in findings).items())


def _run_table(args: argparse.Namespace) -> int:
    project, config = start(args)
    path = Path(args.proposal).resolve()
    proposal = proposals.load_proposal(path)
    hidden = proposals.is_hidden_proposal(
        project, proposal.voice, proposal.volume, _showable(project)
    )
    check = scout_table.check_proposal(project, config, load_table(project), proposal, path)
    if check.errors:
        if hidden:
            print(f"error: {len(check.errors)} refusal(s): {_counts(check.errors)}; nothing "
                  "written", file=sys.stderr)  # fmt: skip
        else:
            for finding in check.errors:
                print(f"error: {finding.code}: {finding.message}", file=sys.stderr)
            print("nothing written", file=sys.stderr)
        return 1
    out = Path(args.out).resolve() if args.out else None
    written = scout_table.write_table(project, proposal, check, out, name=path.stem)
    today = date.today().isoformat()
    swapped = dict(check.replaced)

    def today_part(part: proposals.Part) -> proposals.Part:
        if part.clip not in swapped:
            return part
        clip = swapped[part.clip]
        return dataclasses.replace(part, clip=clip, window=proposals.window_of(project, clip))

    refs = {
        key: dataclasses.replace(ref, parts=tuple(today_part(p) for p in ref.parts))
        for key, ref in proposal.refs.items()
    }
    made = {**proposal.made, **{key: proposals.Made(proposal.dub, today) for key in refs}}
    proposals.save_proposal(path, dataclasses.replace(proposal, refs=refs, made=made))
    if hidden:
        if check.warnings:
            print(f"{len(check.warnings)} warning(s): {_counts(check.warnings)}")
        if check.replaced:
            print(f"{len(check.replaced)} clip(s) found again by their window")
    else:
        for finding in check.warnings:
            print(f"warning: {finding.code}: {finding.message}")
        for old, new in check.replaced:
            print(f"replaced: {old} -> {new} (cut again since; found by its window)")
    print(f"{len(check.rows)} part(s) in {len(refs)} reference(s)")
    shown = f'"{written}"' if any(c.isspace() for c in str(written)) else str(written)
    volume_option = f" --volume {proposal.volume}" if proposal.volume else ""
    command = f"fullcast cast add-many {shown}{volume_option}"
    refused = sorted({f.code for f in check.warnings if f.code in ADD_MANY_REFUSES})
    if refused:  # cast add-many would refuse the table as it is: correct it first
        print(f"next: correct the proposal first ({', '.join(refused)}: cast add-many refuses "
              f"it), run scout table again, then: {command}")  # fmt: skip
    else:
        print(f"next: {command}")
    return 0


# -- draft -------------------------------------------------------------------------------------


def _run_draft(args: argparse.Namespace) -> int:
    target = scout_draft.parse_target(args.target_seconds) if args.target_seconds else None
    project, config = start(args)
    volume = _volume(args.volume)
    done = scout_draft.draft(
        project, config, load_table(project), args.voice, key=args.key, volume=volume,
        replace=args.replace, target=target, recording=args.recording,
    )  # fmt: skip
    if done.selection is not None and done.selection.aside_line():
        print(done.selection.aside_line())
    gap = config.reference.gap
    low, high = target or config.reference.target_seconds
    if done.unmeasured:
        print(f"{done.unmeasured} clip(s) with no distance to the voice's centre: taken after "
              "the others, in story order")  # fmt: skip
    for key in done.written:
        parts = done.proposal.refs[key].parts
        seconds = sum(p.window[1] - p.window[0] for p in parts) + gap * (len(parts) - 1)
        name = "1 key" if done.hidden else key
        print(
            f"{name}: drafted, {len(parts)} part(s), {seconds:.1f} s (aimed at {low:g}-{high:g} s)"
        )
    for key in done.kept:
        name = "1 key" if done.hidden else key
        print(f"{name}: kept, already proposed (--replace drafts it again)")
    if not done.written and not done.kept:
        print("no key drafted: no clean low or mid clip of an admitted media item fits "
              "(see fullcast scout candidates)")  # fmt: skip
    print(f"next: fullcast scout table {done.path}")
    return 0


# -- dataset -----------------------------------------------------------------------------------


def _run_dataset(args: argparse.Namespace) -> int:
    """Counts, seconds and the path only: nothing of the clips (a hidden volume says no more)."""
    project, config = start(args)
    volume = _volume(args.volume)
    done = scout_dataset.build_dataset(project, config, load_table(project), args.voice,
                                       volume=volume, recording=args.recording)  # fmt: skip
    total = done.train + done.validation
    seconds = done.train_seconds + done.validation_seconds
    print(f"training set: {total} clips, {seconds:.1f} s (train {done.train}, "
          f"{done.train_seconds:.1f} s; validation {done.validation}, "
          f"{done.validation_seconds:.1f} s)")  # fmt: skip
    print(f"training set: {done.path}")
    if done.recording:
        given = scout_recordings.holds(done.recordings) or "none"
        print(f"recording {done.recording}; seconds each recording would give: {given} "
              "(--recording SOURCE:rN takes another)")  # fmt: skip
    hidden = volume is not None and project.is_restricted(volume)
    command = f"fullcast cast train {'<voice>' if hidden else args.voice}"
    if volume is not None:
        where = done.path.relative_to(project.root).as_posix()
        command += f' --dataset "{where}"' if " " in where else f" --dataset {where}"
    print(f"next: {command}")
    return 0


def register(subparsers: Any) -> None:
    """Register ``fullcast scout``."""
    parser = subparsers.add_parser(
        "scout", help="find the speakers of dubbed media items and tie them to voices"
    )
    steps = parser.add_subparsers(dest="step", metavar="<step>", required=True)
    speakers = steps.add_parser(
        "speakers", help="who speaks in the prepared media items; add the missing table lines"
    )
    speakers.add_argument("dub", help="the dub group")
    speakers.add_argument(
        "--volume", help="compute on the media items admitted for this volume (written privately)"
    )
    speakers.add_argument(
        "--set", nargs="+", metavar="ID COLUMN=VALUE", help="write columns of a table line"
    )
    speakers.add_argument("--add", metavar="SPEAKER", help="add a line for --volume")
    speakers.add_argument("--project", help="project folder (default: search upwards from here)")
    speakers.set_defaults(handler=_run_speakers)
    cut = steps.add_parser(
        "clips",
        help="cut and measure every line of the chosen speakers in the prepared media items",
    )
    cut.add_argument("dub", help="the dub group")
    which = cut.add_mutually_exclusive_group(required=True)
    which.add_argument("--speaker", nargs="+", metavar="S", help="speakers, or lines by id")
    which.add_argument("--voice", metavar="V", help="the lines of this voice of the book")
    which.add_argument("--all", action="store_true", help="every line used")
    cut.add_argument(
        "--media-items", help="only these media items, as serie-s1:e01-e03, serie-sp:e01"
    )
    cut.add_argument("--project", help="project folder (default: search upwards from here)")
    cut.set_defaults(handler=_run_clips)
    grouping = steps.add_parser(
        "groups", help="group the voices nobody is named for, keeping each group's number"
    )
    grouping.add_argument("dub", help="the dub group")
    grouping.add_argument("--project", help="project folder (default: search upwards from here)")
    grouping.set_defaults(handler=_run_groups)
    scoring = steps.add_parser(
        "emotion", help="score the clips with the emotion model: a sorting key, never a filter"
    )
    scoring.add_argument("dub", help="the dub group")
    scoring.add_argument(
        "--media-items", help="only these media items, as serie-s1:e01-e03, serie-sp:e01"
    )
    scoring.add_argument("--project", help="project folder (default: search upwards from here)")
    scoring.set_defaults(handler=_run_emotion)
    sound = steps.add_parser("recordings", help="find which parts of a source share a recording")
    sound.add_argument("source", help="the source of media/media.toml")
    sound.add_argument("--project", help="project folder (default: search upwards from here)")
    sound.set_defaults(handler=_run_recordings)
    listing = steps.add_parser(
        "candidates", help="list the candidate clips of a voice for its reference"
    )
    listing.add_argument("voice", help="the voice of cast.json")
    listing.add_argument("--key", metavar="K", help="sort for this tone (calm: quietest first)")
    listing.add_argument("--level", choices=candidates.LEVELS, help="keep one register")
    listing.add_argument("--all", action="store_true", help="list the flagged clips too")
    listing.add_argument("--volume", help="search for this volume (default: the common part)")
    listing.add_argument(
        "--recording", metavar="SOURCE:rN",
        help="keep to this recording, or all (default: the main one)",
    )  # fmt: skip
    listing.add_argument("--project", help="project folder (default: search upwards from here)")
    listing.set_defaults(handler=_run_candidates)
    drafting = steps.add_parser(
        "draft", help="draft the ordinary tone of a voice in its proposal, from its clean clips"
    )
    drafting.add_argument("voice", help="the voice of cast.json")
    drafting.add_argument("--key", default="calm", help="the reference key to draft (calm)")
    drafting.add_argument(
        "--volume", help="the proposal for this volume (default: the common part)"
    )
    drafting.add_argument(
        "--replace", action="store_true", help="draft the key again when already proposed"
    )
    drafting.add_argument(
        "--recording", metavar="SOURCE:rN", help="draft from this recording (default: the main one)"
    )
    drafting.add_argument(
        "--target-seconds",
        metavar="MIN-MAX",
        help="the length aimed at by this draft only (default: [reference] target_seconds)",
    )
    drafting.add_argument("--project", help="project folder (default: search upwards from here)")
    drafting.set_defaults(handler=_run_draft)
    training = steps.add_parser(
        "dataset", help="write the training set of a voice from its clean clips, with their text"
    )
    training.add_argument("voice", help="the voice of cast.json")
    training.add_argument("--volume", help="the set for this volume (default: the common part)")
    training.add_argument(
        "--recording", metavar="SOURCE:rN", help="train on this recording (default: the main one)"
    )
    training.add_argument("--project", help="project folder (default: search upwards from here)")
    training.set_defaults(handler=_run_dataset)
    table = steps.add_parser("table", help="check a proposal and write the table of its references")
    table.add_argument("proposal", help="the proposal file (media/proposals/ or media-store/)")
    table.add_argument("--out", metavar="T", help="the table to write (default: build/private/)")
    table.add_argument("--project", help="project folder (default: search upwards from here)")
    table.set_defaults(handler=_run_table)
