"""``fullcast vault``: the vault of a work (docs/vault.md).

Exit codes: 0 success; 1 an error.
"""

from __future__ import annotations

import argparse
from typing import Any

from fullcast.project import Project
from fullcast.vault.store import STORE_DIR, init_store


def _project(args: argparse.Namespace) -> Project:
    return Project.load(args.project) if args.project else Project.find()


def _run_init(args: argparse.Namespace) -> int:
    if init_store(_project(args)):
        print(f"vault created: {STORE_DIR}")
    else:
        print(f"vault already exists: {STORE_DIR}")
    return 0


def register(subparsers: Any) -> None:
    """Register ``fullcast vault``."""
    parser = subparsers.add_parser(
        "vault", help="the vault of the work: what each chapter establishes, dated"
    )
    steps = parser.add_subparsers(dest="step", metavar="<step>", required=True)
    init = steps.add_parser("init", help="create the empty vault (vault-store/)")
    init.set_defaults(handler=_run_init)
    for step in (init,):
        step.add_argument("--project", help="project folder (default: search upwards from here)")
