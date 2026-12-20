"""Commands the page starts (``fullcast.ui.jobs``): a closed list, a list of arguments never
a shell string, detached from the server, their output in a log under ``build/jobs/``.

No test runs a real production: a stand-in script made by the test takes the place of
``python -m fullcast``.
"""

import subprocess
import sys
import textwrap
import time

import pytest

from fullcast.ui import jobs

STAND_IN = """
import sys, time, pathlib
args = sys.argv[1:]
print("stand-in", " ".join(args), flush=True)
root = pathlib.Path(args[args.index("--project") + 1])
if "slow" in args:
    time.sleep(2.0)
(root / "stand-in-done.txt").write_text(" ".join(args), encoding="utf-8")
sys.exit(3 if "fail" in args else 0)
"""


@pytest.fixture
def stand_in(tmp_path, monkeypatch):
    script = tmp_path / "stand_in.py"
    script.write_text(STAND_IN, encoding="utf-8")
    monkeypatch.setattr(jobs, "launcher", lambda: [sys.executable, str(script)])
    return script


@pytest.fixture(autouse=True)
def _a_test_command():
    jobs.allow("echo", lambda project, args: None)
    yield
    jobs.forget("echo")


def wait_for(predicate, seconds=20.0):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.05)
    return False


def test_the_launcher_is_this_interpreter_running_fullcast():
    assert jobs.launcher() == [sys.executable, "-u", "-P", "-m", "fullcast"]
    found = subprocess.run(
        [*jobs.launcher(), "--version"], capture_output=True, text=True, timeout=60
    )
    assert found.returncode == 0, found.stderr
    assert found.stdout.startswith("fullcast ")


def test_a_module_left_in_the_work_folder_is_never_run_by_a_job(tmp_path):
    """A/M-2: the child runs in the work folder; a ``json.py`` or a ``fullcast`` package
    left there must not be imported in place of the real ones (``-P``)."""
    (tmp_path / "json.py").write_text("raise SystemExit('planted json ran')\n", encoding="utf-8")
    planted = tmp_path / "fullcast"
    planted.mkdir()
    (planted / "__init__.py").write_text("raise SystemExit('planted fullcast')\n", "utf-8")
    found = subprocess.run([*jobs.launcher(), "--version"], cwd=tmp_path, capture_output=True,
                           text=True, timeout=60)  # fmt: skip
    assert found.returncode == 0, found.stderr
    assert found.stdout.startswith("fullcast ")


def test_only_a_command_registered_may_start(project, stand_in):
    with pytest.raises(jobs.JobRefused):
        jobs.start(project, ["rm", "-rf", "x"])
    with pytest.raises(jobs.JobRefused):
        jobs.start(project, [])


def test_the_arguments_are_a_list_never_a_shell_string(project, stand_in):
    with pytest.raises(TypeError):
        jobs.start(project, "echo hello")  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        jobs.start(project, ["echo", 3])  # type: ignore[list-item]


def test_a_command_checks_its_own_arguments(project, stand_in):
    def check(project, args):
        if args != ["fine"]:
            raise ValueError("bad argument")

    jobs.allow("checked", check)
    try:
        with pytest.raises(jobs.JobRefused):
            jobs.start(project, ["checked", "--anything"])
        assert jobs.job(jobs.start(project, ["checked", "fine"])) is not None
    finally:
        jobs.forget("checked")


def test_a_job_is_started_detached_with_its_output_in_a_log(project, stand_in, monkeypatch):
    seen = {}
    real = subprocess.Popen

    def spy(argv, **options):
        seen["argv"], seen["options"] = argv, options
        return real(argv, **options)

    monkeypatch.setattr(jobs.subprocess, "Popen", spy)
    job_id = jobs.start(project, ["echo", "hello"])
    options = seen["options"]
    assert isinstance(seen["argv"], list)
    assert seen["argv"] == [
        sys.executable, str(stand_in), "echo", "hello", "--project", str(project.root)
    ]  # fmt: skip
    assert options.get("shell", False) is False
    assert options["stdin"] == subprocess.DEVNULL
    assert options["stderr"] == subprocess.STDOUT
    assert options["close_fds"] is True
    assert options["cwd"] == str(project.root)
    if sys.platform == "win32":
        flags = options["creationflags"]
        assert flags & subprocess.CREATE_NEW_PROCESS_GROUP
        assert flags & subprocess.CREATE_NO_WINDOW  # no console window, even for its children
        assert not flags & subprocess.DETACHED_PROCESS
    else:
        assert options["start_new_session"] is True
    job = jobs.job(job_id)
    assert job.log.parent == project.root / "build" / "jobs"
    assert job.log.name == f"{job_id}.log"
    assert wait_for(lambda: not job.running())
    assert job.code() == 0
    log = job.log.read_text(encoding="utf-8")
    assert log.splitlines()[0].startswith("$ fullcast echo hello --project ")
    assert "stand-in echo hello" in log


def test_the_state_of_a_job_says_how_it_ended(project, stand_in):
    job = jobs.job(jobs.start(project, ["echo", "slow", "fail"]))
    assert job.running() and job.code() is None
    assert wait_for(lambda: not job.running())
    assert job.code() == 3
    view = job.view()
    assert view == {"id": job.id, "command": "echo", "running": False, "code": 3}


def test_a_job_id_is_a_plain_segment(project, stand_in):
    job_id = jobs.start(project, ["echo"])
    assert jobs.JOB_ID.fullmatch(job_id)
    assert jobs.job("../x") is None and jobs.job("nope") is None


def test_the_running_job_of_a_key_is_found(project, stand_in):
    job = jobs.job(jobs.start(project, ["echo", "slow"], key="echo:vol01"))
    assert jobs.running(project, "echo:vol01") is job
    assert jobs.running(project, "echo:vol02") is None
    assert wait_for(lambda: not job.running())
    assert jobs.running(project, "echo:vol01") is None


HOST = """
import sys
sys.path[:0] = {paths!r}
from fullcast.project import Project
from fullcast.ui import jobs
jobs.launcher = lambda: [sys.executable, {script!r}]
jobs.allow("echo", lambda project, args: None)
job = jobs.job(jobs.start(Project.load({root!r}), ["echo", "slow"]))
print(job.pid, flush=True)
"""


def test_a_job_outlives_the_process_that_started_it(project, stand_in, tmp_path):
    host = tmp_path / "host.py"
    host.write_text(
        textwrap.dedent(HOST).format(paths=sys.path, script=str(stand_in), root=str(project.root)),
        encoding="utf-8",
    )
    started = subprocess.run(
        [sys.executable, str(host)], capture_output=True, text=True, timeout=60
    )  # the host has ended when run returns: its job goes on alone
    assert started.returncode == 0, started.stderr
    done = project.root / "stand-in-done.txt"
    assert not done.exists()
    assert wait_for(done.exists)
    assert done.read_text(encoding="utf-8").startswith("echo slow --project")
