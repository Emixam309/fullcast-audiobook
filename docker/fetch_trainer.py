"""Fetch the training code into the engine image, file by file, each checked before it is kept.

The manifest (``voxcpm-trainer.sha256``) names a public repository, a commit, and each file to
take with its SHA-256 checksum. Each file is read at its address at that commit, checked against
its SHA-256 checksum, and written as is under ``<output>.part``; only when all of them are right is
that folder renamed to ``<output>``. This code is run to train voices: a file that is not the
pinned one never reaches the output folder.

Usage: ``python fetch_trainer.py MANIFEST OUTPUT_DIR``. Standard library only.
"""

from __future__ import annotations

import hashlib
import os
import re
import shutil
import sys
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

# A file of the training code weighs a few dozen kilobytes: a server sending more is wrong.
MAX_FILE_BYTES = 8 << 20
_CHUNK = 1 << 16

_REPOSITORY = re.compile(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+")
_COMMIT = re.compile(r"[0-9a-fA-F]{40}")
_DIGEST = re.compile(r"[0-9a-f]{64}")  # as hashlib writes it: parse_manifest lowers the case
_FILE_LINE = re.compile(r"([0-9a-fA-F]{64})  (.+)")
_PATH_CHARACTERS = re.compile(r"[A-Za-z0-9_./-]+")


class FetchError(Exception):
    """The training code could not be fetched; the message holds on one line."""


def _repository_problem(repository: str) -> str | None:
    if not _REPOSITORY.fullmatch(repository) or any(
        part in (".", "..") for part in repository.split("/")
    ):
        return f"the repository {repository!r} is not of the form owner/name"
    return None


def _commit_problem(commit: str) -> str | None:
    if not _COMMIT.fullmatch(commit):
        return f"the commit {commit!r} is not 40 hexadecimal characters"
    return None


def _path_problem(path: str) -> str | None:
    """Why ``path`` could leave the output folder or change its address, or None."""
    if not _PATH_CHARACTERS.fullmatch(path):
        return (
            f"the path {path!r} has a character other than letters, digits, '.', '_', '-' "
            "and '/' (an absolute path, a backslash, a space...)"
        )
    if any(part in ("", ".", "..") for part in path.split("/")):
        return f"the path {path!r} is absolute, or has an empty, '.' or '..' component"
    return None


@dataclass(frozen=True)
class Manifest:
    repository: str
    commit: str
    files: tuple[tuple[str, str], ...]  # (path, sha256)

    def __post_init__(self) -> None:
        problems = [_repository_problem(self.repository), _commit_problem(self.commit)]
        seen = set()
        for path, digest in self.files:
            problems.append(_path_problem(path))
            if not _DIGEST.fullmatch(digest):
                problems.append(
                    f"the checksum of {path!r} is not 64 lowercase hexadecimal characters"
                )
            if path in seen:
                problems.append(f"the path {path!r} is listed twice")
            seen.add(path)
        if not self.files:
            problems.append("no file is listed")
        problems = [p for p in problems if p]
        if problems:
            raise ValueError(f"invalid manifest: {problems[0]}")


def parse_manifest(text: str) -> Manifest:
    """Read a manifest: ``# repository: owner/name``, ``# commit: <40 hex>``, then lines
    ``<sha256>  <path>``. Blank lines and other ``#`` lines are ignored.

    Raises ``ValueError``, naming the faulty line by its number.
    """
    header: dict[str, str] = {}
    files: list[tuple[str, str]] = []
    first_line: dict[str, int] = {}
    number = 0
    for number, line in enumerate(text.splitlines(), start=1):
        if not line.strip():
            continue
        if line.startswith("#"):
            for key, check in (("repository", _repository_problem), ("commit", _commit_problem)):
                if line.startswith(f"# {key}:"):
                    if key in header:
                        raise ValueError(f"line {number}: a second '# {key}:' header")
                    if files:
                        raise ValueError(
                            f"line {number}: the '# {key}:' header comes after a file line"
                        )
                    value = line[len(f"# {key}:") :].strip()
                    problem = check(value)
                    if problem:
                        raise ValueError(f"line {number}: {problem}")
                    header[key] = value.lower() if key == "commit" else value
            continue
        for key in ("repository", "commit"):
            if key not in header:
                raise ValueError(f"line {number}: a file line comes before the '# {key}:' header")
        match = _FILE_LINE.fullmatch(line)
        if not match:
            raise ValueError(
                f"line {number}: expected '<64 hexadecimal characters>  <path>' "
                "(two spaces between them)"
            )
        digest, path = match.group(1).lower(), match.group(2)
        problem = _path_problem(path)
        if problem:
            raise ValueError(f"line {number}: {problem}")
        if path in first_line:
            raise ValueError(
                f"line {number}: the path {path!r} is already listed on line {first_line[path]}"
            )
        first_line[path] = number
        files.append((path, digest))
    for key in ("repository", "commit"):
        if key not in header:
            raise ValueError(f"line {max(number, 1)}: the manifest has no '# {key}:' header")
    if not files:
        raise ValueError(f"line {max(number, 1)}: the manifest lists no file")
    return Manifest(header["repository"], header["commit"], tuple(files))


def raw_url(manifest: Manifest, path: str) -> str:
    """Address of ``path`` in the manifest's repository, at its commit."""
    return f"https://raw.githubusercontent.com/{manifest.repository}/{manifest.commit}/{path}"


class _Refused(OSError):
    """A read refused by this module; its message holds no address and is shown as it is."""


class _HttpsOnlyRedirects(urllib.request.HTTPRedirectHandler):
    """Follow redirects to https addresses only (the standard limit of redirects stays)."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not newurl.lower().startswith("https://"):
            raise _Refused("a redirect to an address that is not https was refused")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _open(url: str):
    request = urllib.request.Request(url, headers={"User-Agent": "fullcast-engine"})
    return urllib.request.build_opener(_HttpsOnlyRedirects()).open(request, timeout=60)


def read_url(url: str) -> bytes:
    """Content at ``url``, an https address; at most ``MAX_FILE_BYTES`` bytes are read."""
    if not url.lower().startswith("https://"):
        raise _Refused("an address that is not https was refused")
    chunks = []
    n = 0
    with _open(url) as response:
        # never more than one byte past the bound is asked for
        while chunk := response.read(min(_CHUNK, MAX_FILE_BYTES + 1 - n)):
            n += len(chunk)
            if n > MAX_FILE_BYTES:
                raise _Refused(
                    f"the server sent more than {MAX_FILE_BYTES} bytes, "
                    "more than any file of the training code"
                )
            chunks.append(chunk)
    return b"".join(chunks)


READ = read_url


def _fetch_failure(path: str, error: Exception) -> str:
    """One line on why ``path`` could not be fetched, and what to do; never an address.

    Only this module's own refusals keep their message: any other may hold an address.
    """
    if isinstance(error, _Refused):
        return f"{path} of the training code could not be fetched: {error}"
    if isinstance(error, urllib.error.HTTPError) and error.code in (404, 410):
        return (
            f"{path} of the training code could not be fetched (HTTP {error.code}): the "
            "repository, the commit or a path of the manifest is wrong, or the repository is "
            "gone; nothing to retry, the manifest is to be reviewed"
        )
    kind = (
        f"HTTP {error.code}" if isinstance(error, urllib.error.HTTPError) else type(error).__name__
    )
    return (
        f"{path} of the training code could not be fetched ({kind}): "
        "check the network, then build again"
    )


def _remove(path: Path) -> None:
    if path.is_dir() and not path.is_symlink():
        shutil.rmtree(path)
    elif os.path.lexists(path):
        path.unlink()


def fetch(manifest: Manifest, output: Path, *, get: Callable[[str], bytes] | None = None) -> int:
    """Fetch every file of ``manifest`` into ``output``, each checked; the number of files.

    ``get(url) -> bytes`` reads an address; by default the module's ``READ``, read at call time.
    ``output`` must not exist; nothing is left under it, nor under ``<output>.part``, on failure.
    """
    if get is None:
        get = READ
    output = Path(output).absolute()
    if os.path.lexists(output):
        raise FetchError(f"{output} already exists: remove it, or fetch into another folder")
    part = output.with_name(output.name + ".part")
    try:
        _remove(part)  # left by an interrupted build
        part.mkdir(parents=True)
    except OSError as error:
        raise FetchError(
            f"cannot prepare {part} ({type(error).__name__}): check that its folder is writable"
        ) from None
    try:
        for path, expected in manifest.files:
            try:
                data = get(raw_url(manifest, path))
            except Exception as error:
                raise FetchError(_fetch_failure(path, error)) from None
            got = hashlib.sha256(data).hexdigest()
            if got != expected:
                raise FetchError(
                    f"{path} of the training code does not match its SHA-256 checksum "
                    f"(expected {expected}, got {got}): nothing was kept; the manifest or the "
                    "server is wrong"
                )
            target = part.joinpath(*path.split("/"))
            try:
                target.parent.mkdir(parents=True, exist_ok=True)
                with open(target, "wb") as out:  # bytes as they are, line endings included
                    out.write(data)
            except OSError as error:
                raise FetchError(
                    f"cannot write {path} under {part} ({type(error).__name__}): "
                    "check that the folder is writable"
                ) from None
        try:
            os.rename(part, output)
        except OSError as error:
            raise FetchError(
                f"cannot rename {part} to {output} ({type(error).__name__}): "
                "check that the folder is writable and that nothing else uses it"
            ) from None
    except BaseException:
        shutil.rmtree(part, ignore_errors=True)
        raise
    return len(manifest.files)


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if len(args) != 2:
        print("usage: python fetch_trainer.py MANIFEST OUTPUT_DIR", file=sys.stderr)
        return 2
    manifest_path, output = args
    try:
        try:
            text = Path(manifest_path).read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as error:
            raise FetchError(
                f"cannot read the manifest {manifest_path} ({type(error).__name__}): "
                "check its path, it must be a UTF-8 text file"
            ) from None
        try:
            manifest = parse_manifest(text)
        except ValueError as error:
            raise ValueError(f"{manifest_path}, {error}: correct the manifest") from None
        n = fetch(manifest, Path(output))
    except (FetchError, ValueError) as error:
        print(f"fetch_trainer: {error}", file=sys.stderr)
        return 1
    print(f"fetched {n} files of {manifest.repository} at {manifest.commit} into {output}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
