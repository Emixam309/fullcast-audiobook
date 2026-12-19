"""``python -m fullcast``: the same as the ``fullcast`` command (the page starts its commands
this way, with the interpreter it runs on)."""

from fullcast.cli import main

if __name__ == "__main__":
    raise SystemExit(main())
