"""``fullcast ui``: start the page's local server for the work here, and open the page.

The server is imported only when the command runs: other commands do not load it.
"""

from __future__ import annotations

import argparse
import sys
import webbrowser
from typing import Any

from fullcast.project import Project


def _port(text: str) -> int:
    try:
        value = int(text)
    except ValueError:
        raise argparse.ArgumentTypeError("a port is a number from 0 to 65535") from None
    if not 0 <= value <= 65535:
        raise argparse.ArgumentTypeError("a port is a number from 0 to 65535")
    return value


def _run_ui(args: argparse.Namespace) -> int:
    from fullcast.ui.server import make_server

    project = Project.load(args.project) if args.project else Project.find()
    server = make_server(project, port=args.port)
    try:
        print(f"fullcast ui: {server.url}")
        print("Keep this address to yourself: it carries the key of this session.")
        print("Press Ctrl+C to stop the page; productions started from it keep running.")
        sys.stdout.flush()
        server.warm()
        if not args.no_open:
            webbrowser.open(server.url)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            print("Stopped.")
    finally:
        server.stop()
    return 0


def register(subparsers: Any) -> None:
    """Register ``fullcast ui``."""
    parser = subparsers.add_parser(
        "ui", help="open the local page to follow and steer a production"
    )
    parser.add_argument(
        "--port", type=_port, default=0, help="port on 127.0.0.1 (default: a free one)"
    )
    parser.add_argument(
        "--no-open", action="store_true", help="print the address without opening a browser"
    )
    parser.add_argument("--project", help="project folder (default: search upwards from here)")
    parser.set_defaults(handler=_run_ui)
