"""``fullcast bank``: the voices kept from one work to the next (``fullcast.casting.bank``)."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from fullcast import machine, spoilers
from fullcast.casting import bank
from fullcast.casting.commands import _project
from fullcast.project import find_root


def _json(data: Any) -> None:
    print(json.dumps(data, ensure_ascii=False, indent=2))


def _length(seconds: float | None) -> str:
    return "length unknown" if seconds is None else f"{seconds:.1f} s"


def _run_folder(args: argparse.Namespace) -> int:
    if args.path is None:
        print(f"voice bank: {bank.bank_folder().as_posix()}")
        return 0
    folder = Path(args.path).expanduser().resolve()
    if find_root(folder) is not None:
        raise bank.BankError(
            "{path}: this folder is inside a work; the voice bank is shared by all of them: "
            "choose one outside",
            path=folder,
        )
    try:
        folder.mkdir(parents=True, exist_ok=True)
    except OSError as error:
        raise bank.BankError(
            "{path}: this folder cannot be made (" + type(error).__name__ + ")", path=folder
        ) from None
    settings = machine.set_bank_folder(folder)
    print(f"voice bank: {folder.as_posix()}, for every work of this user ({settings})")
    return 0


def _run_add(args: argparse.Namespace) -> int:
    project = _project(args)
    done = bank.add_voice(
        project, args.voice, args.volume, label=args.label, description=args.describe or "",
        rights=args.rights or "",
    )  # fmt: skip
    entry = done.entry
    if done.new:
        print(f"in the voice bank: {entry.id}: {len(entry.refs)} reference(s), "
              f"{_length(entry.seconds)}")  # fmt: skip
        if entry.lora:
            print("note: this voice plays with a LoRA, which stays in this work alone")
    else:
        message = "already in the voice bank with the same content, no new entry"
        if not entry.unread and bank.is_hidden_voice(project, args.voice, args.volume):
            # kept before the boundary was set: its id may hold the name
            where = spoilers.write_private(project, args.volume, {"entry": entry.id})
            print(f"{message} [details: {where}]")
        else:
            print(f"{message}: {entry.id}")
    if done.linked:
        print(f"{done.linked} reference(s) of this work now read the bank; {done.removed} file(s) "
              "left the work; approvals and takes hold")  # fmt: skip
    if done.leftovers:
        print(spoilers.redact(
            project, args.volume,
            "note: {count} file(s) of the work, which nothing reads any more, could not be "
            "removed: remove them by hand",
            {"files": list(done.leftovers)}, count=len(done.leftovers),
        ))  # fmt: skip
    return 0


def _run_list(args: argparse.Namespace) -> int:
    found, unreadable = bank.entries(bank.bank_folder())
    shown = [
        entry
        for entry in found
        if args.language in (None, entry.language) and entry.matches(args.search or "")
    ]
    if args.json:
        _json([entry.public() for entry in shown])
        return 0
    for entry in shown:
        facts = entry.public()
        marks = ["timbre only"] if entry.timbre_only else []
        columns = [entry.id, entry.label, entry.language, ", ".join(facts["keys"] + marks),
                   _length(entry.seconds), entry.description]  # fmt: skip
        print("  ".join(text for text in columns if text))
    print(f"{len(shown)} voice(s) of {len(found)} in the bank")
    if unreadable:
        print(f"{unreadable} folder(s) of the bank whose {bank.ENTRY_FILE} cannot be read")
    return 0


def _run_show(args: argparse.Namespace) -> int:
    entry = bank.find_entry(bank.bank_folder(), args.entry)
    print(f"{entry.id}: {entry.label}")
    if entry.description:
        print(f"  {entry.description}")
    print(f"  language: {entry.language}" + (", timbre only" if entry.timbre_only else ""))
    voice = "a voice of a volume not read yet" if entry.unread else entry.voice
    print(f"  from: {entry.work}, {voice}, {entry.date}")
    print(f"  rights: {entry.rights or 'nothing noted'}")
    if entry.lora:
        print("  it played with a LoRA there, which the bank does not hold")
    for ref in entry.refs:
        print(f"  {entry.shown_key(ref)}\t{_length(ref.seconds)}\t{ref.path.as_posix()}")
        if text := entry.shown_text(ref):
            print(f"    {text}")
    return 0


def _run_use(args: argparse.Namespace) -> int:
    project = _project(args)
    entry = bank.find_entry(bank.bank_folder(), args.entry)
    used = bank.use_entry(project, entry, args.voice, args.volume)
    print(
        f"{len(used.refs)} reference(s) of this voice now read the voice bank, nothing copied; "
        "the voice is not approved"
    )
    if used.foreign:
        print(
            f"the entry is in another language ({entry.language}) than this work "
            f"({project.language}): the voice is timbre only, its acting will be weak"
        )
    volume = args.volume or "<vol>"
    print(
        f"next: listen with `fullcast audition {volume}`, then approve the voice with "
        "`fullcast cast approve <voice>`" + (f" --volume {args.volume}" if args.volume else "")
    )
    return 0


def _run_detach(args: argparse.Namespace) -> int:
    project = _project(args)
    if (args.voice is None) != args.all:
        raise bank.BankError("name a voice, or give --all for every voice of this work")
    done = bank.detach(project, args.voice, args.volume)
    if not done.refs:
        print("nothing here reads the voice bank: nothing to bring back")
        return 0
    # file names hold the voices' names: details, hidden past read_up_to as those of cast add
    print(
        spoilers.redact(
            project,
            args.volume,
            "{count} reference(s) read this work again; {files} recording(s) copied from the "
            "voice bank, which keeps them; approvals and takes hold",
            {"written": ", ".join(p.relative_to(project.root).as_posix() for p in done.files)},
            count=done.refs,
            files=len(done.files),
        )
    )
    return 0


def _run_edit(args: argparse.Namespace) -> int:
    given = {"label": args.label, "description": args.describe, "rights": args.rights}
    changes = {name: words for name, words in given.items() if words is not None}
    if not changes:
        raise bank.BankError("give at least one of --label, --describe and --rights")
    entry = bank.edit_entry(bank.find_entry(bank.bank_folder(), args.entry), changes)
    print(f"{entry.id}: {entry.label}")
    print(f"  {entry.description or 'no description'}")
    print(f"  rights: {entry.rights or 'nothing noted'}")
    return 0


def _run_remove(args: argparse.Namespace) -> int:
    entry = bank.find_entry(bank.bank_folder(), args.entry)
    removal = bank.removal_of(entry)
    leftovers = bank.remove_entry(entry, removal) if args.yes else []
    done, stay = ("removed", "stayed") if args.yes else ("would remove", "would stay")
    print(f"{done} {entry.id} ({entry.label}) and {len(removal.sounds)} sound(s)")
    if removal.unreadable:
        print(f"every sound {stay}: {removal.unreadable} folder(s) of the bank cannot be read, "
              "and may name them")  # fmt: skip
    if removal.shared:
        print(f"{removal.shared} sound(s) {stay}: another entry plays them")
    for work, count, readable in removal.read:
        where = f"{work.title} ({work.folder.as_posix()})"
        if readable:
            print(f"{count} sound(s) {stay}: read by {where}; to bring them back into it: "
                  f'fullcast bank detach --all --project "{work.folder.as_posix()}"')  # fmt: skip
        else:
            print(f"{count} sound(s) {stay}: the cast.json of {where} cannot be read")
    for work in removal.not_found:
        print(f"note: {work.title} is no longer at {work.folder.as_posix()} (moved, or a drive not "
              "connected?): whether it reads these sounds is not known")  # fmt: skip
    for path in leftovers:
        print(f"could not be removed: {path.as_posix()}")
    if not args.yes:
        print("run it again with --yes to remove it")
    return 0


def register(subparsers: Any) -> None:
    """Register ``fullcast bank``."""
    parser = subparsers.add_parser("bank", help="the voice bank: voices kept for the next works")
    steps = parser.add_subparsers(dest="step", metavar="<step>", required=True)
    folder = steps.add_parser("folder", help="show the folder of the bank, or set it")
    folder.add_argument("path", nargs="?", help="the folder, outside every work (made if needed)")
    folder.set_defaults(handler=_run_folder)
    add = steps.add_parser(
        "add", help="move a voice of this work into the bank, which it then reads"
    )
    add.add_argument("voice", help="the voice of cast.json")
    add.add_argument("--volume", help="the voice as this volume plays it")
    add.add_argument("--label", help="what the bank calls it (default: the name of the voice)")
    add.add_argument("--describe", metavar="TEXT", help="how it sounds: age, tone, accent")
    add.add_argument("--rights", metavar="TEXT", help="where it comes from, what is allowed")
    add.set_defaults(handler=_run_add)
    listing = steps.add_parser("list", help="the voices of the bank")
    listing.add_argument("--language", help="those of one language (fr, en...)")
    listing.add_argument("--search", metavar="WORDS", help="those that hold every one of these")
    listing.add_argument("--json", action="store_true", help="machine-readable output")
    listing.set_defaults(handler=_run_list)
    show = steps.add_parser("show", help="one voice of the bank, with the paths of its sounds")
    show.add_argument("entry", help="its id (fullcast bank list)")
    show.set_defaults(handler=_run_show)
    use = steps.add_parser("use", help="make a voice of this work read the bank, to be approved")
    use.add_argument("entry", help="its id (fullcast bank list)")
    use.add_argument("voice", help="the voice of cast.json that gets it (created when new)")
    use.add_argument("--volume", help="write it in this volume's block")
    use.set_defaults(handler=_run_use)
    detach = steps.add_parser("detach", help="bring recordings of the bank back into this work")
    detach.add_argument("voice", nargs="?", help="the voice of cast.json that reads the bank")
    detach.add_argument("--all", action="store_true", help="every voice of this work")
    detach.add_argument("--volume", help="in this volume's block alone")
    detach.set_defaults(handler=_run_detach)
    edit = steps.add_parser("edit", help="correct the words that describe a voice of the bank")
    edit.add_argument("entry", help="its id (fullcast bank list), which stays")
    edit.add_argument("--label", help="what the bank calls it")
    edit.add_argument("--describe", metavar="TEXT", help="how it sounds: age, tone, accent")
    edit.add_argument("--rights", metavar="TEXT", help="where it comes from, what is allowed")
    edit.set_defaults(handler=_run_edit)
    remove = steps.add_parser("remove", help="remove a voice from the bank")
    remove.add_argument("entry", help="its id (fullcast bank list)")
    remove.add_argument("--yes", action="store_true", help="remove it (else: say what would go)")
    remove.set_defaults(handler=_run_remove)
    for step in (add, use, detach):
        step.add_argument("--project", help="project folder (default: search upwards from here)")
