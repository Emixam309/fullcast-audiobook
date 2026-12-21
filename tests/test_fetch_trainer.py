"""The training code fetch of the engine image (docker/fetch_trainer.py), tested on the host."""

import hashlib
import importlib.util
import re
import sys
import urllib.error
import urllib.request
from pathlib import Path

import pytest

DOCKER = Path(__file__).resolve().parent.parent / "docker"
COMMIT = "0123456789abcdef0123456789abcdef01234567"

# The module's real address opener, kept here and not on the module: only the test of the opener
# itself uses it, after it has replaced what the opener would reach.
_REAL = {}


@pytest.fixture(scope="module")
def trainer():
    spec = importlib.util.spec_from_file_location(
        "fetch_trainer_under_test", DOCKER / "fetch_trainer.py"
    )
    module = importlib.util.module_from_spec(spec)
    sys.modules["fetch_trainer_under_test"] = module  # dataclasses look their module up there
    spec.loader.exec_module(module)
    _REAL["open"] = module._open
    return module


class NetworkBlocked(BaseException):
    """Raised by any attempt to open an address; not an Exception, so nothing can swallow it."""


@pytest.fixture(autouse=True)
def no_network(trainer, monkeypatch):
    """No test can reach a server: the module's address opener refuses.

    Only the module object of this file (``fetch_trainer_under_test``) is patched.
    """

    def refuse(url):
        raise NetworkBlocked(f"a test tried to open {url}")

    monkeypatch.setattr(trainer, "_open", refuse)


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


FILES = {
    "LICENSE": b"trial license\n",
    "src/pkg/crlf.py": b"line one\r\nline two\r\n",
    "src/pkg/empty.py": b"",
}


def manifest_text(files=FILES, repository="someone/trial", commit=COMMIT) -> str:
    lines = [f"# repository: {repository}", f"# commit: {commit}"]
    lines += [f"{sha256(data)}  {path}" for path, data in files.items()]
    return "\n".join(lines) + "\n"


class FakeGet:
    """A fake server: a dictionary from address to bytes, counting what it is asked for."""

    def __init__(self, trainer, files=FILES, repository="someone/trial", commit=COMMIT):
        prefix = f"https://raw.githubusercontent.com/{repository}/{commit}/"
        self.content = {prefix + path: data for path, data in files.items()}
        self.urls = []

    def __call__(self, url: str) -> bytes:
        self.urls.append(url)
        return self.content[url]


# -- parse_manifest ---------------------------------------------------------------------------


def test_a_manifest_of_three_files_is_read(trainer):
    manifest = trainer.parse_manifest(manifest_text())
    assert manifest == trainer.Manifest(
        "someone/trial", COMMIT, tuple((path, sha256(data)) for path, data in FILES.items())
    )


def test_blank_lines_and_other_comments_are_ignored(trainer):
    text = "\n# a note\n" + manifest_text().replace("\n", "\n\n# another note\n", 1)
    assert trainer.parse_manifest(text) == trainer.parse_manifest(manifest_text())


def test_a_manifest_is_a_frozen_dataclass(trainer):
    manifest = trainer.parse_manifest(manifest_text())
    with pytest.raises(AttributeError):
        manifest.commit = "f" * 40


def refused(trainer, text: str, line: int) -> str:
    with pytest.raises(ValueError) as caught:
        trainer.parse_manifest(text)
    message = str(caught.value)
    assert f"line {line}:" in message
    assert "\n" not in message
    return message


GOOD = "a" * 64


@pytest.mark.parametrize(
    "text, line",
    [
        (f"# commit: {COMMIT}\n{GOOD}  LICENSE\n", 2),  # no repository header
        (f"# repository: someone/trial\n{GOOD}  LICENSE\n", 2),  # no commit header
        ("# repository: someone/trial\n", 1),  # no commit header, no file line
        (f"{GOOD}  LICENSE\n# repository: someone/trial\n# commit: {COMMIT}\n", 1),
        (f"# repository: a/b\n# repository: a/b\n# commit: {COMMIT}\n{GOOD}  LICENSE\n", 2),
    ],
)
def test_a_missing_or_misplaced_header_is_refused(trainer, text, line):
    message = refused(trainer, text, line)
    assert "header" in message


@pytest.mark.parametrize(
    "repository", ["trial", "a/b/c", "/trial", "a/", "../b", "a/..", "a b/c", "a/b?x", ""]
)
def test_a_repository_not_of_the_form_owner_name_is_refused(trainer, repository):
    refused(trainer, manifest_text(repository=repository), 1)


@pytest.mark.parametrize("commit", ["0123abc", COMMIT + "0", "g" * 40, COMMIT[:-1] + " ", ""])
def test_a_commit_not_of_40_hexadecimal_characters_is_refused(trainer, commit):
    refused(trainer, manifest_text(commit=commit), 2)


@pytest.mark.parametrize(
    "line",
    [
        f"{'a' * 63}  LICENSE",
        f"{'a' * 65}  LICENSE",
        f"{'z' * 64}  LICENSE",
        f"{GOOD} LICENSE",
        f"{GOOD}\tLICENSE",
        f"{GOOD}  ",
        f" {GOOD}  LICENSE",
        "LICENSE",
    ],
)
def test_a_line_not_of_the_form_checksum_path_is_refused(trainer, line):
    head = manifest_text(files={})
    refused(trainer, head + line + "\n", 3)


@pytest.mark.parametrize(
    "path",
    [
        "/etc/trial",
        "C:/trial",
        "src\\trial.py",
        "../trial",
        "src/../../trial",
        "src//trial.py",
        "src/trial/",
        "./trial",
        "src/trial.py?x=1",
        "src/trial file.py",
    ],
)
def test_a_path_that_could_leave_the_folder_is_refused(trainer, path):
    head = manifest_text(files={})
    message = refused(trainer, f"{head}{GOOD}  LICENSE\n{GOOD}  {path}\n", 4)
    assert "path" in message


@pytest.mark.parametrize(
    "path",
    ["src/trial%2e%2e.py", "src/trial.py#x", "src/tra\u0456n.py"],  # \u0456: Cyrillic i
)
def test_a_path_outside_the_allowed_characters_is_refused(trainer, path):
    head = manifest_text(files={})
    message = refused(trainer, f"{head}{GOOD}  {path}\n", 3)
    assert "character" in message


def test_a_path_listed_twice_is_refused(trainer):
    head = manifest_text(files={})
    message = refused(trainer, f"{head}{GOOD}  LICENSE\n{'b' * 64}  LICENSE\n", 4)
    assert "line 3" in message  # where it was first listed


def test_a_manifest_without_a_file_line_is_refused(trainer):
    refused(trainer, manifest_text(files={}) + "# only a note\n", 3)


def test_a_manifest_built_by_hand_is_checked_too(trainer):
    for files in [(("../trial", GOOD),), (("a", GOOD), ("a", GOOD)), (("a", "x" * 64),), ()]:
        with pytest.raises(ValueError):
            trainer.Manifest("someone/trial", COMMIT, files)
    with pytest.raises(ValueError):
        trainer.Manifest("trial", COMMIT, (("a", GOOD),))
    with pytest.raises(ValueError):
        trainer.Manifest("someone/trial", "abc", (("a", GOOD),))


# -- raw_url ----------------------------------------------------------------------------------


def test_raw_url_is_the_address_of_the_file_at_the_commit(trainer):
    manifest = trainer.parse_manifest(manifest_text())
    assert trainer.raw_url(manifest, "src/pkg/crlf.py") == (
        f"https://raw.githubusercontent.com/someone/trial/{COMMIT}/src/pkg/crlf.py"
    )


# -- fetch with a fake get --------------------------------------------------------------------


def tree(folder: Path) -> dict[str, bytes]:
    return {
        p.relative_to(folder).as_posix(): p.read_bytes() for p in folder.rglob("*") if p.is_file()
    }


def test_fetch_writes_the_tree_byte_for_byte(trainer, tmp_path):
    get = FakeGet(trainer)
    output = tmp_path / "opt" / "trainer"
    n = trainer.fetch(trainer.parse_manifest(manifest_text()), output, get=get)
    assert n == 3
    assert tree(output) == FILES  # CRLF kept, the empty file there
    assert not (tmp_path / "opt" / "trainer.part").exists()
    assert sorted(p.name for p in (tmp_path / "opt").iterdir()) == ["trainer"]
    assert len(get.urls) == 3


def test_a_wrong_byte_in_the_second_file_leaves_nothing(trainer, tmp_path):
    get = FakeGet(trainer)
    url = next(u for u in get.content if u.endswith("crlf.py"))
    get.content[url] = b"line one\r\nline twO\r\n"
    output = tmp_path / "trainer"
    with pytest.raises(trainer.FetchError) as caught:
        trainer.fetch(trainer.parse_manifest(manifest_text()), output, get=get)
    message = str(caught.value)
    assert "src/pkg/crlf.py" in message
    assert "checksum" in message
    assert "://" not in message and "\n" not in message
    assert len(get.urls) == 2  # stopped at the first wrong file
    assert list(tmp_path.iterdir()) == []


def test_a_failing_get_leaves_nothing(trainer, tmp_path):
    def get(url):
        if url.endswith("empty.py"):
            raise urllib.error.URLError("connection refused")
        return FakeGet(trainer)(url)

    with pytest.raises(trainer.FetchError) as caught:
        trainer.fetch(trainer.parse_manifest(manifest_text()), tmp_path / "trainer", get=get)
    message = str(caught.value)
    assert "src/pkg/empty.py" in message
    assert "could not be fetched" in message
    assert "check the network" in message
    assert "checksum" not in message
    assert "://" not in message and "\n" not in message
    assert list(tmp_path.iterdir()) == []


def fetch_failure(trainer, tmp_path, get=None) -> str:
    with pytest.raises(trainer.FetchError) as caught:
        trainer.fetch(trainer.parse_manifest(manifest_text()), tmp_path / "trainer", get=get)
    message = str(caught.value)
    assert "://" not in message and "\n" not in message
    assert list(tmp_path.iterdir()) == []
    return message


@pytest.mark.parametrize("code", [404, 410])
def test_a_missing_file_points_at_the_manifest(trainer, tmp_path, code):
    def get(url):
        raise urllib.error.HTTPError(url, code, "Gone", {}, None)

    message = fetch_failure(trainer, tmp_path, get)
    assert f"HTTP {code}" in message and "LICENSE" in message
    assert "manifest" in message and "nothing to retry" in message
    assert "network" not in message


@pytest.mark.parametrize("code", [403, 500, 503])
def test_another_http_error_keeps_the_network_advice(trainer, tmp_path, code):
    def get(url):
        raise urllib.error.HTTPError(url, code, "Error", {}, None)

    message = fetch_failure(trainer, tmp_path, get)
    assert f"HTTP {code}" in message and "check the network" in message


def test_a_refused_redirect_keeps_its_own_message(trainer, tmp_path):
    def get(url):
        trainer._HttpsOnlyRedirects().redirect_request(
            urllib.request.Request(url), None, 302, "Found", {}, "http://example.invalid/x"
        )

    message = fetch_failure(trainer, tmp_path, get)
    assert "LICENSE" in message
    assert "a redirect to an address that is not https was refused" in message
    assert "network" not in message


def test_a_body_too_large_keeps_its_own_message(trainer, tmp_path, monkeypatch):
    monkeypatch.setattr(trainer, "MAX_FILE_BYTES", 1000)
    server = FakeServer(None)  # never ends
    monkeypatch.setattr(trainer, "_open", server)
    message = fetch_failure(trainer, tmp_path)  # through READ and read_url
    assert "LICENSE" in message
    assert "more than 1000 bytes" in message
    assert "network" not in message
    assert len(server.urls) == 1 and server.responses[0].sent <= 1001


def test_an_existing_output_is_refused_before_any_request(trainer, tmp_path):
    output = tmp_path / "trainer"
    output.mkdir()
    (output / "keep.txt").write_bytes(b"mine")
    get = FakeGet(trainer)
    with pytest.raises(trainer.FetchError):
        trainer.fetch(trainer.parse_manifest(manifest_text()), output, get=get)
    assert get.urls == []
    assert tree(output) == {"keep.txt": b"mine"}
    assert not (tmp_path / "trainer.part").exists()


def test_a_part_left_by_an_interrupted_build_is_removed(trainer, tmp_path):
    part = tmp_path / "trainer.part"
    (part / "src").mkdir(parents=True)
    (part / "src" / "stale.py").write_bytes(b"stale")
    output = tmp_path / "trainer"
    assert trainer.fetch(trainer.parse_manifest(manifest_text()), output, get=FakeGet(trainer)) == 3
    assert tree(output) == FILES
    assert not part.exists()


def test_fetch_without_get_uses_read_at_call_time(trainer, tmp_path, monkeypatch):
    fake = FakeGet(trainer)
    monkeypatch.setattr(trainer, "READ", fake)
    output = tmp_path / "trainer"
    assert trainer.fetch(trainer.parse_manifest(manifest_text()), output) == 3
    assert len(fake.urls) == 3
    assert tree(output) == FILES


def test_the_default_reader_is_read_url(trainer):
    assert trainer.READ is trainer.read_url


# -- the network is blocked in these tests ----------------------------------------------------


def test_the_network_block_makes_a_test_fail(trainer, tmp_path):
    with pytest.raises(NetworkBlocked):
        trainer.read_url("https://example.invalid/trial")
    with pytest.raises(NetworkBlocked):  # through fetch and READ, not turned into a FetchError
        trainer.fetch(trainer.parse_manifest(manifest_text()), tmp_path / "trainer")
    assert list(tmp_path.iterdir()) == []


# -- read_url, against fake servers -----------------------------------------------------------


class FakeResponse:
    """Serves ``data`` (endless if None), counting what it is asked for."""

    def __init__(self, data: bytes | None):
        self.data = data
        self.offset = 0
        self.sent = 0
        self.reads = 0

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def read(self, size: int = -1) -> bytes:
        assert size > 0, "an unbounded read was asked for"
        self.reads += 1
        if self.data is None:
            chunk = b"x" * size
        else:
            chunk = self.data[self.offset : self.offset + size]
            self.offset += len(chunk)
        self.sent += len(chunk)
        return chunk


class FakeServer:
    def __init__(self, data: bytes | None):
        self.data = data
        self.urls = []
        self.responses = []

    def __call__(self, url):
        self.urls.append(url)
        self.responses.append(FakeResponse(self.data))
        return self.responses[-1]


def test_read_url_returns_the_whole_content(trainer, monkeypatch):
    data = bytes(range(256)) * 1000
    server = FakeServer(data)
    monkeypatch.setattr(trainer, "_open", server)
    assert trainer.read_url("https://example.invalid/trial") == data
    assert server.urls == ["https://example.invalid/trial"]


def test_read_url_stops_past_its_bound(trainer, monkeypatch):
    monkeypatch.setattr(trainer, "MAX_FILE_BYTES", 1000)
    server = FakeServer(None)  # never ends
    monkeypatch.setattr(trainer, "_open", server)
    with pytest.raises(trainer._Refused) as caught:
        trainer.read_url("https://example.invalid/trial")
    assert "://" not in str(caught.value)
    assert server.responses[0].sent <= 1001


def test_a_file_at_the_bound_is_read(trainer, monkeypatch):
    monkeypatch.setattr(trainer, "MAX_FILE_BYTES", 1000)
    monkeypatch.setattr(trainer, "_open", FakeServer(b"y" * 1000))
    assert trainer.read_url("https://example.invalid/trial") == b"y" * 1000


def test_the_bound_is_far_above_any_code_file_and_far_below_a_large_download(trainer):
    assert 1 << 20 <= trainer.MAX_FILE_BYTES <= 64 << 20


@pytest.mark.parametrize(
    "url", ["http://example.invalid/trial", "file:///etc/passwd", "ftp://example.invalid/x"]
)
def test_an_address_that_is_not_https_is_refused_before_any_request(trainer, monkeypatch, url):
    server = FakeServer(b"never")
    monkeypatch.setattr(trainer, "_open", server)
    with pytest.raises(trainer._Refused) as caught:
        trainer.read_url(url)
    assert server.urls == []
    assert "://" not in str(caught.value)


def test_the_opener_sends_the_user_agent_and_refuses_plain_redirects(trainer, monkeypatch):
    seen = {}

    class FakeOpener:
        def open(self, request, timeout):
            seen["request"] = request
            seen["timeout"] = timeout
            return FakeResponse(b"ok")

    def build_opener(*handlers):
        seen["handlers"] = handlers
        return FakeOpener()

    monkeypatch.setattr(trainer.urllib.request, "build_opener", build_opener)  # before the real
    monkeypatch.setattr(trainer, "_open", _REAL["open"])
    assert trainer.read_url("https://example.invalid/trial") == b"ok"
    assert seen["request"].full_url == "https://example.invalid/trial"
    assert seen["request"].get_header("User-agent") == "fullcast-engine"
    assert seen["timeout"] == 60
    assert [type(h) for h in seen["handlers"]] == [trainer._HttpsOnlyRedirects]


def test_a_redirect_to_an_address_that_is_not_https_is_refused(trainer):
    handler = trainer._HttpsOnlyRedirects()
    request = urllib.request.Request("https://example.invalid/a")
    with pytest.raises(trainer._Refused) as caught:
        handler.redirect_request(request, None, 302, "Found", {}, "http://example.invalid/b")
    assert "://" not in str(caught.value)
    followed = handler.redirect_request(
        request, None, 302, "Found", {}, "https://example.invalid/b"
    )
    assert followed.full_url == "https://example.invalid/b"
    assert handler.max_redirections == urllib.request.HTTPRedirectHandler.max_redirections


# -- main -------------------------------------------------------------------------------------


def write_manifest(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "trial.sha256"
    path.write_bytes(text.encode("utf-8"))
    return path


def test_main_fetches_and_says_so(trainer, tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(trainer, "READ", FakeGet(trainer))
    output = tmp_path / "trainer"
    assert trainer.main([str(write_manifest(tmp_path, manifest_text())), str(output)]) == 0
    out = capsys.readouterr().out
    assert out == f"fetched 3 files of someone/trial at {COMMIT} into {output}\n"
    assert tree(output) == FILES


def test_main_fails_on_a_wrong_checksum(trainer, tmp_path, monkeypatch, capsys):
    get = FakeGet(trainer)
    url = next(u for u in get.content if u.endswith("LICENSE"))
    get.content[url] = b"another license\n"
    monkeypatch.setattr(trainer, "READ", get)
    output = tmp_path / "trainer"
    assert trainer.main([str(write_manifest(tmp_path, manifest_text())), str(output)]) == 1
    err = capsys.readouterr().err
    assert "LICENSE" in err and err.count("\n") == 1 and "://" not in err
    assert not output.exists() and not (tmp_path / "trainer.part").exists()


def test_main_fails_on_a_bad_or_missing_manifest(trainer, tmp_path, capsys):
    bad = write_manifest(tmp_path, manifest_text(commit="abc"))
    assert trainer.main([str(bad), str(tmp_path / "out")]) == 1
    assert "line 2" in capsys.readouterr().err
    assert trainer.main([str(tmp_path / "absent.sha256"), str(tmp_path / "out")]) == 1
    assert capsys.readouterr().err.count("\n") == 1
    (tmp_path / "binary.sha256").write_bytes(b"\xff\xfe\x00")
    assert trainer.main([str(tmp_path / "binary.sha256"), str(tmp_path / "out")]) == 1
    assert capsys.readouterr().err.count("\n") == 1
    assert not (tmp_path / "out").exists()


@pytest.mark.parametrize("argv", [[], ["only-one"], ["a", "b", "c"]])
def test_main_wants_two_arguments(trainer, argv, capsys):
    assert trainer.main(argv) == 2
    assert "usage" in capsys.readouterr().err


# -- the real manifest ------------------------------------------------------------------------

MANIFEST = DOCKER / "voxcpm-trainer.sha256"

# SHA-256 of the bytes of the manifest as committed (checked against the task's list).
MANIFEST_SHA256 = "730677ae1d781d655a9542767a90494aac040dde3af5a3063cc6a00f009efc7d"


def test_the_whole_real_manifest_is_pinned():
    assert hashlib.sha256(MANIFEST.read_bytes()).hexdigest() == MANIFEST_SHA256


def test_the_real_manifest_is_read(trainer):
    manifest = trainer.parse_manifest(MANIFEST.read_text(encoding="utf-8"))
    assert manifest.repository == "OpenBMB/VoxCPM"
    assert manifest.commit == "f772e498a45fbb5fb8e13fbf9b9c48be9fe33e69"
    assert len(manifest.files) == 41
    paths = [path for path, _ in manifest.files]
    for needed in [
        "LICENSE",
        "conf/voxcpm_v2/voxcpm_finetune_lora.yaml",
        "scripts/train_voxcpm_finetune.py",
        "src/voxcpm/training/__init__.py",
    ]:
        assert needed in paths
    for path in paths:
        assert path == "LICENSE" or path.startswith(("conf/", "scripts/", "src/voxcpm/"))


def test_the_real_manifest_has_the_form_of_the_task(trainer):
    data = MANIFEST.read_bytes()
    assert b"\r" not in data
    assert data.endswith(b"\n") and not data.endswith(b"\n\n")
    lines = data.decode("ascii").split("\n")[:-1]
    assert len(lines) == 43
    assert lines[:2] == [
        "# repository: OpenBMB/VoxCPM",
        "# commit: f772e498a45fbb5fb8e13fbf9b9c48be9fe33e69",
    ]
    for line in lines[2:]:
        assert re.fullmatch(r"[0-9a-f]{64}  [A-Za-z0-9_./-]+", line), line
    assert lines[2] == "4f10acc209addacfad28293315c74c4cd648f771ee1263a748f1781d1e0265e4  LICENSE"
    assert lines[-1] == (
        "48e591c4117cc7eea2e3fd54363d2bcf0f306b70e994320eacf0e025636bae27  "
        "src/voxcpm/zipenhancer.py"
    )
