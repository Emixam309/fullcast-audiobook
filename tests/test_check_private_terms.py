import importlib.util
import os
import subprocess
import sys
from pathlib import Path

import pytest

TOOL = Path(__file__).resolve().parents[1] / "tools" / "check_private_terms.py"

AUTHOR_NAME = "Zanzibar Quill"
AUTHOR_EMAIL = "zq@example.invalid"


def load_tool():
    spec = importlib.util.spec_from_file_location("check_private_terms", TOOL)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def git(repo: Path, *args: str, name: str = "Plain Dev", email: str = "dev@example.invalid"):
    env = {
        **os.environ,
        # the developer's own git settings (a signing key, hooks) stay out of these commits
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_AUTHOR_NAME": name,
        "GIT_AUTHOR_EMAIL": email,
        "GIT_COMMITTER_NAME": name,
        "GIT_COMMITTER_EMAIL": email,
    }
    subprocess.run(
        ["git", "-c", "core.autocrlf=false", *args],
        cwd=repo,
        env=env,
        check=True,
        capture_output=True,
    )


def commit(repo: Path, message: str, **identity):
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "--allow-empty", "-m", message, **identity)


def write(repo: Path, rel: str, data: str | bytes):
    path = repo / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(data, str):
        data = data.encode("utf-8")
    path.write_bytes(data)


def run_tool(repo: Path, terms: list[str], *flags: str, raw: str | None = None):
    list_file = repo.parent / "terms.txt"
    list_file.write_text(raw if raw is not None else "\n".join(terms), encoding="utf-8")
    return subprocess.run(
        [sys.executable, str(TOOL), str(list_file), *flags],
        cwd=repo,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )


@pytest.fixture
def repo(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    git(root, "init", "-q", "-b", "main")
    return root


def test_clean_repo_exits_zero(repo):
    write(repo, "a.txt", "nothing to see here\n")
    commit(repo, "initial")
    result = run_tool(repo, ["Wolfgang"])
    assert result.returncode == 0, result.stdout
    assert result.stdout == ""


def test_term_only_in_deleted_file_is_found_in_history(repo):
    write(repo, "secret.txt", "line one\nthe Wolfgang line\n")
    commit(repo, "add")
    (repo / "secret.txt").unlink()
    commit(repo, "remove")
    result = run_tool(repo, ["wolfgang"])
    assert result.returncode == 1
    sha = subprocess.run(
        ["git", "rev-list", "--max-parents=0", "HEAD"],
        cwd=repo,
        capture_output=True,
        text=True,
    ).stdout.strip()
    line = next(row for row in result.stdout.splitlines() if "secret.txt" in row)
    fields = line.split("\t")
    assert fields[0] == sha
    assert fields[1] == "secret.txt"
    assert fields[2] == "2"
    assert fields[3] == "wolfgang"


def test_path_hit(repo):
    write(repo, "docs/Wolfgang notes.txt", "harmless\n")
    commit(repo, "add")
    result = run_tool(repo, ["Wolfgang"])
    assert result.returncode == 1
    assert any("Wolfgang notes.txt" in row for row in result.stdout.splitlines())


def test_commit_message_hit(repo):
    write(repo, "a.txt", "ok\n")
    commit(repo, "fix the Wolfgang bug")
    result = run_tool(repo, ["Wolfgang"])
    assert result.returncode == 1
    assert "message" in result.stdout


def test_identity_hit_and_skip_identity_flag(repo):
    write(repo, "a.txt", "ok\n")
    commit(repo, "initial", name=AUTHOR_NAME, email=AUTHOR_EMAIL)
    assert run_tool(repo, ["Zanzibar"]).returncode == 1
    assert run_tool(repo, ["zq@example.invalid"]).returncode == 1
    assert run_tool(repo, ["Zanzibar", "zq@example.invalid"], "--skip-identity").returncode == 0


def test_term_inside_longer_word_is_not_a_hit(repo):
    write(repo, "a.txt", "Wolfgangs and unWolfgang\n")
    commit(repo, "initial")
    assert run_tool(repo, ["Wolfgang"]).returncode == 0


@pytest.mark.parametrize(
    "text",
    ["wolfgang_ref.wav", "Wolfgang2", "x_wolfgang", "12Wolfgang", "a-Wolfgang-b"],
)
def test_underscore_and_digits_are_separators(repo, text):
    write(repo, "a.txt", text + "\n")
    commit(repo, "initial")
    assert run_tool(repo, ["Wolfgang"]).returncode == 1


def test_underscore_in_path_is_a_hit(repo):
    write(repo, "wolfgang_ref.wav.txt", "harmless\n")
    commit(repo, "initial")
    assert run_tool(repo, ["Wolfgang"]).returncode == 1


def tag(repo, tag_name, message, **identity):
    git(repo, "tag", "-a", tag_name, "-m", message, **identity)


def test_annotated_tag_message_is_scanned(repo):
    write(repo, "a.txt", "ok\n")
    commit(repo, "initial")
    tag(repo, "v1", "release for Wolfgang")
    result = run_tool(repo, ["Wolfgang"])
    assert result.returncode == 1
    assert "<tag-message>" in result.stdout


def test_tagger_identity_with_and_without_flag(repo):
    write(repo, "a.txt", "ok\n")
    commit(repo, "initial")
    tag(repo, "v1", "release", name=AUTHOR_NAME, email=AUTHOR_EMAIL)
    assert run_tool(repo, ["Zanzibar"]).returncode == 1
    assert run_tool(repo, ["zq@example.invalid"]).returncode == 1
    assert run_tool(repo, ["Zanzibar", "zq@example.invalid"], "--skip-identity").returncode == 0


def test_ref_names_are_scanned(repo):
    write(repo, "a.txt", "ok\n")
    commit(repo, "initial")
    git(repo, "branch", "feature/Wolfgang-fix")
    result = run_tool(repo, ["Wolfgang"])
    assert result.returncode == 1
    assert "refs/heads/feature/Wolfgang-fix" in result.stdout


def test_shallow_repository_exits_two(repo, tmp_path):
    write(repo, "a.txt", "one\n")
    commit(repo, "one")
    write(repo, "a.txt", "two\n")
    commit(repo, "two")
    shallow = tmp_path / "shallow"
    subprocess.run(
        ["git", "clone", "-q", "--depth", "1", repo.as_uri(), str(shallow)],
        check=True,
        capture_output=True,
    )
    result = run_tool(shallow, ["Wolfgang"])
    assert result.returncode == 2
    assert "shallow" in result.stderr.lower()


def test_missing_blob_exits_two(repo):
    write(repo, "a.txt", "payload that will vanish\n")
    commit(repo, "initial")
    sha = subprocess.run(
        ["git", "rev-parse", "HEAD:a.txt"], cwd=repo, capture_output=True, text=True
    ).stdout.strip()
    loose = repo / ".git" / "objects" / sha[:2] / sha[2:]
    loose.chmod(0o666)
    loose.unlink()
    result = run_tool(repo, ["Wolfgang"])
    assert result.returncode == 2
    assert "missing" in result.stderr.lower()


def test_replace_refs_are_ignored(repo):
    write(repo, "a.txt", "Wolfgang\n")
    commit(repo, "with term")
    old = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=repo, capture_output=True, text=True
    ).stdout.strip()
    write(repo, "a.txt", "clean\n")
    commit(repo, "clean")
    git(repo, "replace", old, "HEAD")
    assert run_tool(repo, ["Wolfgang"]).returncode == 1


def test_latin1_file_with_accented_term_is_found(repo):
    write(repo, "a.txt", b"caf\xe9 \xc9lodie\n")
    commit(repo, "initial")
    assert run_tool(repo, ["\u00e9lodie"]).returncode == 1


@pytest.mark.parametrize("encoding", ["utf-16", "utf-16-be"])
def test_utf16_file_is_decoded_not_skipped(repo, encoding):
    data = b"\xff\xfe" if encoding == "utf-16" else b"\xfe\xff"
    codec = "utf-16-le" if encoding == "utf-16" else "utf-16-be"
    write(repo, "a.txt", data + "hello\nWolfgang\n".encode(codec))
    commit(repo, "initial")
    result = run_tool(repo, ["Wolfgang"])
    assert result.returncode == 1
    assert "skipped 0 binary" in result.stderr


def test_accent_sensitive_case_insensitive(repo):
    write(repo, "a.txt", "Élodie and elodie\n")
    commit(repo, "initial")
    accented = run_tool(repo, ["élodie"])
    assert accented.returncode == 1
    lines = {r.split("\t")[2] for r in accented.stdout.splitlines() if "a.txt" in r}
    assert lines == {"1"}  # only the accented spelling matches
    plain = run_tool(repo, ["ELODIE"])
    assert plain.returncode == 1


@pytest.mark.parametrize(
    ("term", "text"),
    [
        ("Hans Muller", "met Hans Muller today"),
        ("nas/share", "mounted at //nas/share/books"),
        ("C:\\Users\\bob", "path C:\\Users\\bob\\x"),
        ("/home/bob/", "in /home/bob/work"),
        ("bob.", "hello bob. bye"),
        ("\\\\host\\share", "see \\\\host\\share\\dir"),
    ],
)
def test_terms_with_spaces_and_non_word_characters(repo, term, text):
    write(repo, "a.txt", text + "\n")
    commit(repo, "initial")
    assert run_tool(repo, [term]).returncode == 1


def test_trailing_nonword_term_still_needs_leading_boundary(repo):
    write(repo, "a.txt", "xbob. here\n")
    commit(repo, "initial")
    assert run_tool(repo, ["bob."]).returncode == 0


def test_worktree_includes_untracked_but_not_ignored(repo):
    write(repo, ".gitignore", "ignored.txt\n")
    write(repo, "a.txt", "ok\n")
    commit(repo, "initial")
    write(repo, "ignored.txt", "Wolfgang\n")
    assert run_tool(repo, ["Wolfgang"]).returncode == 0
    write(repo, "untracked.txt", "Wolfgang\n")
    result = run_tool(repo, ["Wolfgang"])
    assert result.returncode == 1
    assert result.stdout.startswith("worktree\tuntracked.txt\t1\tWolfgang")


def test_all_refs_are_scanned(repo):
    write(repo, "a.txt", "ok\n")
    commit(repo, "initial")
    git(repo, "checkout", "-q", "-b", "side")
    write(repo, "b.txt", "Wolfgang\n")
    commit(repo, "side work")
    git(repo, "checkout", "-q", "main")
    assert run_tool(repo, ["Wolfgang"]).returncode == 1


def test_binary_files_are_skipped_and_counted(repo):
    write(repo, "blob.bin", b"\x00\x01Wolfgang\x00")
    write(repo, "a.txt", "ok\n")
    commit(repo, "initial")
    result = run_tool(repo, ["Wolfgang"])
    assert result.returncode == 0
    assert "skipped 1 binary blob(s) in history, 1 in worktree" in result.stderr


def test_list_file_comments_and_blank_lines_ignored(repo):
    write(repo, "a.txt", "contains comment word\nWolfgang\n")
    commit(repo, "initial")
    raw = "# comment word\n\n   \nWolfgang  \n"
    result = run_tool(repo, [], raw=raw)
    assert result.returncode == 1
    assert {row.split("\t")[3] for row in result.stdout.splitlines()} == {"Wolfgang"}


def test_usage_errors_exit_two(repo, tmp_path):
    missing = subprocess.run(
        [sys.executable, str(TOOL), str(tmp_path / "nope.txt")],
        cwd=repo,
        capture_output=True,
        text=True,
    )
    assert missing.returncode == 2
    noargs = subprocess.run([sys.executable, str(TOOL)], cwd=repo, capture_output=True, text=True)
    assert noargs.returncode == 2
    empty = run_tool(repo, [], raw="# only a comment\n")
    assert empty.returncode == 2


def test_not_a_git_repo_exits_two(tmp_path):
    plain = tmp_path / "plain"
    plain.mkdir()
    assert run_tool(plain, ["x"]).returncode == 2


def test_build_pattern_is_unit_testable():
    tool = load_tool()
    pattern = tool.build_pattern("Hans Muller")
    assert pattern.search("hans muller")
    assert not pattern.search("hans mullers")
