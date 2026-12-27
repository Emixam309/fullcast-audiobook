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
    entry, new = bank.add_voice(
        project, args.voice, args.volume, label=args.label, description=args.describe or "",
        rights=args.rights or "",
    )  # fmt: skip
    if new:
        print(f"in the voice bank: {entry.id}: {len(entry.refs)} reference(s), "
              f"{_length(entry.seconds)}")  # fmt: skip
        if entry.lora:
            print("note: this voice plays with a LoRA, which is not copied")
        return 0
    message = "already in the voice bank with the same content, nothing written"
    if not entry.unread and bank.is_hidden_voice(project, args.voice, args.volume):
        # kept before the boundary was set: its id may hold the name
        where = spoilers.write_private(project, args.volume, {"entry": entry.id})
        print(f"{message} [details: {where}]")
    else:
        print(f"{message}: {entry.id}")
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
    # file names hold the voice's name: details, hidden past read_up_to as those of cast add
    print(
        spoilers.redact(
            project,
            args.volume,
            "{count} reference(s) copied from the voice bank; the voice is not approved",
            None  # its keys are not said (Entry.shown_key)
            if entry.unread
            else {"files": ", ".join(p.relative_to(project.root).as_posix() for p in used.files)},
            count=len(used.files),
        )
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


def _run_remove(args: argparse.Namespace) -> int:
    entry = bank.find_entry(bank.bank_folder(), args.entry)
    files = sum(1 for path in entry.folder.rglob("*") if path.is_file())
    what = f"{entry.id} ({entry.label}): {files} file(s) in {entry.folder.as_posix()}"
    if not args.yes:
        print(f"would remove {what}")
        print("the works that use this voice keep their copy; run it again with --yes to remove it")
        return 0
    bank.remove_entry(entry)
    print(f"removed {what}")
    return 0


def register(subparsers: Any) -> None:
    """Register ``fullcast bank``."""
    parser = subparsers.add_parser("bank", help="the voice bank: voices kept for the next works")
    steps = parser.add_subparsers(dest="step", metavar="<step>", required=True)
    folder = steps.add_parser("folder", help="show the folder of the bank, or set it")
    folder.add_argument("path", nargs="?", help="the folder, outside every work (made if needed)")
    folder.set_defaults(handler=_run_folder)
    add = steps.add_parser("add", help="copy a voice of this work into the bank")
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
    use = steps.add_parser("use", help="copy a voice of the bank into this work, to be approved")
    use.add_argument("entry", help="its id (fullcast bank list)")
    use.add_argument("voice", help="the voice of cast.json that gets it (created when new)")
    use.add_argument("--volume", help="write it in this volume's block")
    use.set_defaults(handler=_run_use)
    remove = steps.add_parser("remove", help="remove a voice from the bank")
    remove.add_argument("entry", help="its id (fullcast bank list)")
    remove.add_argument("--yes", action="store_true", help="remove it (else: say what would go)")
    remove.set_defaults(handler=_run_remove)
    for step in (add, use):
        step.add_argument("--project", help="project folder (default: search upwards from here)")
