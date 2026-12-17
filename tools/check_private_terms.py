#!/usr/bin/env python3
"""Check a git repository for private terms listed in a file kept outside the repo.

Usage: check_private_terms.py LIST_FILE [--repo DIR] [--skip-identity]

LIST_FILE is a UTF-8 file with one term per line; blank lines and lines starting
with '#' are ignored. Matching is case-insensitive, accent-sensitive and whole-word:
a term is not matched inside a longer word (digits and underscores are separators).
Terms may contain spaces, slashes, backslashes, and may start or end with a non-word character.

Scanned across the full history of all refs: file contents, file paths, commit messages,
author and committer names and e-mails, ref names, annotated tag messages and tagger
identities; plus the working tree (tracked files and untracked files that are not ignored).
Non-UTF-8 text is also read as Latin-1; UTF-16 files with a BOM are decoded. Other binary
files are skipped and counted. Shallow repositories and missing objects are errors (exit 2).

Output (stdout): one tab-separated line per hit: commit (or "worktree"), path, line,
term. Pseudo-paths: "<commit-message>", "<author-name>", "<author-email>",
"<committer-name>", "<committer-email>". A summary goes to stderr.
Exit code: 0 clean, 1 hits found, 2 usage error.
"""

import argparse
import codecs
import re
import subprocess
import sys
import threading
import unicodedata
from collections.abc import Iterator
from pathlib import Path

ZERO_SHA_CHARS = {"0"}
BINARY_SNIFF_BYTES = 8000


class UsageError(Exception):
    pass


def normalize(text: str) -> str:
    return unicodedata.normalize("NFC", text)


def load_terms(list_file: Path) -> list[str]:
    try:
        raw = list_file.read_text(encoding="utf-8-sig")
    except OSError as exc:
        raise UsageError(f"cannot read term list: {exc}") from exc
    terms = []
    for line in raw.splitlines():
        stripped = line.strip()
        if stripped and not stripped.startswith("#"):
            terms.append(normalize(stripped))
    if not terms:
        raise UsageError("term list contains no terms")
    return terms


def build_pattern(term: str) -> re.Pattern[str]:
    """Whole-word, case-insensitive pattern; boundaries only where the term has a word edge.

    Only letters block a match: digits and underscores count as separators, so a term is
    found inside ``name_ref.wav`` or ``name2`` but not inside a longer word such as ``names``.
    """
    body = re.escape(term)
    before = r"(?<![^\W\d_])" if re.match(r"\w", term[0]) else ""
    after = r"(?![^\W\d_])" if re.match(r"\w", term[-1]) else ""
    return re.compile(before + body + after, re.IGNORECASE)


class Scanner:
    def __init__(self, terms: list[str]):
        self.patterns = [(term, build_pattern(term)) for term in terms]
        self.hits: list[tuple[str, str, str, str]] = []
        self._seen: set[tuple[str, str, str, str]] = set()
        self.skipped_history = 0
        self.skipped_worktree = 0

    def _add(self, where: str, path: str, line: str, term: str) -> None:
        key = (where, path, line, term)
        if key not in self._seen:
            self._seen.add(key)
            self.hits.append(key)

    def scan_text(self, where: str, path: str, text: str) -> None:
        text = normalize(text)
        for term, pattern in self.patterns:
            for match in pattern.finditer(text):
                self._add(where, path, str(text.count("\n", 0, match.start()) + 1), term)

    def scan_path(self, where: str, path: str) -> None:
        text = normalize(path)
        for term, pattern in self.patterns:
            if pattern.search(text):
                self._add(where, path, "-", term)

    def scan_bytes(self, where: str, path: str, data: bytes) -> None:
        if data.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
            try:
                self.scan_text(where, path, data.decode("utf-16"))
                return
            except UnicodeDecodeError:
                pass
        if b"\x00" in data[:BINARY_SNIFF_BYTES]:
            if where == "worktree":
                self.skipped_worktree += 1
            else:
                self.skipped_history += 1
            return
        try:
            self.scan_text(where, path, data.decode("utf-8-sig"))
        except UnicodeDecodeError:
            # Not UTF-8: scan a lossy UTF-8 reading and a Latin-1 reading (hits de-duplicated).
            self.scan_text(where, path, data.decode("utf-8", errors="replace"))
            self.scan_text(where, path, data.decode("latin-1"))


def git_command(repo: Path, *args: str) -> list[str]:
    # --no-replace-objects: refs/replace must not hide history from the scan.
    return ["git", "--no-replace-objects", "-C", str(repo), *args]


def run_git(repo: Path, *args: str) -> bytes:
    result = subprocess.run(git_command(repo, *args), capture_output=True)
    if result.returncode != 0:
        message = result.stderr.decode("utf-8", errors="replace").strip()
        raise UsageError(f"git {' '.join(args[:2])} failed: {message}")
    return result.stdout


def scan_commit_metadata(repo: Path, scanner: Scanner, skip_identity: bool) -> None:
    fmt = "%H%x01%an%x01%ae%x01%cn%x01%ce%x01%B"
    out = run_git(repo, "log", "--all", "-z", f"--format={fmt}")
    labels = ["<author-name>", "<author-email>", "<committer-name>", "<committer-email>"]
    for record in out.decode("utf-8", errors="replace").split("\0"):
        if not record.strip():
            continue
        sha, *rest = record.lstrip("\n").split("\x01", 5)
        message = rest[-1]
        scanner.scan_text(sha, "<commit-message>", message)
        if not skip_identity:
            for label, value in zip(labels, rest[:4], strict=True):
                scanner.scan_text(sha, label, value)


def scan_refs(repo: Path, scanner: Scanner, skip_identity: bool) -> None:
    """Scan ref names, and for annotated tags the message and tagger identity."""
    fmt = "%(refname)%01%(objecttype)%01%(taggername)%01%(taggeremail)%01%(contents)%02"
    out = run_git(repo, "for-each-ref", f"--format={fmt}").decode("utf-8", errors="replace")
    for record in out.split("\x02"):
        if not record.strip():
            continue
        name, kind, tagger, email, contents = record.lstrip("\n").split("\x01", 4)
        if name.startswith("refs/replace/"):
            continue
        scanner.scan_path("refs", name)
        if kind == "tag":
            scanner.scan_text(name, "<tag-message>", contents)
            if not skip_identity:
                scanner.scan_text(name, "<tagger-name>", tagger)
                scanner.scan_text(name, "<tagger-email>", email)


def history_blobs(repo: Path) -> tuple[dict[str, tuple[str, str]], dict[str, str]]:
    """Return (blob sha -> (earliest commit, path), every path ever seen -> earliest commit)."""
    out = run_git(
        repo, "log", "--all", "--root", "-m", "--raw", "--no-abbrev", "--no-renames",
        "-z", "--format=@@@%H",
    ).decode("utf-8", errors="replace")  # fmt: skip
    tokens = out.split("\0")
    blobs: dict[str, tuple[str, str]] = {}
    paths: dict[str, str] = {}
    commit = ""
    i = 0
    while i < len(tokens):
        token = tokens[i].lstrip("\n")
        i += 1
        if token.startswith("@@@"):
            commit = token[3:]
        elif token.startswith(":") and i < len(tokens):
            fields = token[1:].split()
            path = tokens[i]
            i += 1
            paths[path] = commit  # newest first, so the last write is the earliest commit
            new_mode, new_sha = fields[1], fields[3]
            if new_mode != "160000" and set(new_sha) != ZERO_SHA_CHARS:
                blobs[new_sha] = (commit, path)  # likewise: earliest wins
    return blobs, paths


def blob_contents(repo: Path, shas: list[str]) -> Iterator[tuple[str, bytes]]:
    """Stream blob contents through a single `git cat-file --batch` process."""
    proc = subprocess.Popen(
        git_command(repo, "cat-file", "--batch"),
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
    )

    def feed() -> None:
        try:
            for sha in shas:
                proc.stdin.write(sha.encode() + b"\n")
            proc.stdin.close()
        except (BrokenPipeError, OSError):
            pass

    writer = threading.Thread(target=feed, daemon=True)
    writer.start()
    try:
        for _ in shas:
            header = proc.stdout.readline().split()
            if len(header) < 3 or header[1] != b"blob":
                raise UsageError(
                    f"object missing or unreadable in the object database: {header[:1]}; "
                    "history cannot be scanned completely"
                )
            size = int(header[2])
            data = proc.stdout.read(size)
            proc.stdout.read(1)  # trailing newline
            yield header[0].decode(), data
    finally:
        proc.stdout.close()
        proc.wait()
        writer.join()


def scan_history(repo: Path, scanner: Scanner) -> None:
    blobs, paths = history_blobs(repo)
    for path, commit in paths.items():
        scanner.scan_path(commit, path)
    for sha, data in blob_contents(repo, list(blobs)):
        commit, path = blobs[sha]
        scanner.scan_bytes(commit, path, data)


def scan_worktree(repo: Path, scanner: Scanner, ignore: set[Path]) -> None:
    out = run_git(repo, "ls-files", "-z", "--cached", "--others", "--exclude-standard")
    for raw in out.split(b"\0"):
        if not raw:
            continue
        rel = raw.decode("utf-8", errors="replace")
        scanner.scan_path("worktree", rel)
        full = repo / rel
        try:
            if full.resolve() in ignore or not full.is_file():
                continue
            data = full.read_bytes()
        except OSError:
            continue
        scanner.scan_bytes("worktree", rel, data)


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description="Find private terms in a git repository.")
    parser.add_argument("list_file", type=Path, help="UTF-8 file, one term per line")
    parser.add_argument("--repo", type=Path, default=Path("."), help="repository (default: .)")
    parser.add_argument(
        "--skip-identity",
        action="store_true",
        help="do not scan author/committer names and e-mails",
    )
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        return 2 if exc.code else 0
    try:
        terms = load_terms(args.list_file)
        repo = args.repo.resolve()
        run_git(repo, "rev-parse", "--git-dir")
        if run_git(repo, "rev-parse", "--is-shallow-repository").strip() == b"true":
            raise UsageError("shallow repository: history is incomplete; fetch it fully first")
        scanner = Scanner(terms)
        has_commits = subprocess.run(
            git_command(repo, "rev-parse", "--verify", "-q", "--all"),
            capture_output=True,
        ).stdout.strip()
        if has_commits:
            scan_commit_metadata(repo, scanner, args.skip_identity)
            scan_refs(repo, scanner, args.skip_identity)
            scan_history(repo, scanner)
        scan_worktree(repo, scanner, {args.list_file.resolve()})
    except UsageError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    for where, path, line, term in scanner.hits:
        print(f"{where}\t{path}\t{line}\t{term}")
    print(
        f"{len(scanner.hits)} hit(s); skipped {scanner.skipped_history} binary blob(s) in history, "
        f"{scanner.skipped_worktree} in worktree",
        file=sys.stderr,
    )
    return 1 if scanner.hits else 0


if __name__ == "__main__":
    sys.exit(main())
