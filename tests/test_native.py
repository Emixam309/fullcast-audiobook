"""The engine on Windows without Docker: which engine runs, its command, its installation (with a
stand-in for uv and for the engine's Python: nothing is downloaded, no GPU)."""

import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

from fullcast import gpu_activity, machine, native
from fullcast.container import ContainerLauncher
from fullcast.engine import settings
from fullcast.native import EngineError, NativeEngine, NativeLauncher, default_launcher
from fullcast.project import Project
from fullcast.session import WorkerSession
from fullcast.spoilers import FullcastError
from test_session import alive, wait_dead

ROOT = Path(__file__).resolve().parent.parent
DOCKER = ROOT / "docker"


def with_runtime(project: Project, runtime: str) -> Project:
    config = project.root / "project.toml"
    text = config.read_text(encoding="utf-8")
    config.write_text(text.replace('# runtime = "auto"', f'runtime = "{runtime}"'), "utf-8")
    return Project.load(project.root)


def installed_engine(folder: Path) -> NativeEngine:
    engine = NativeEngine(folder)
    engine.python.mkdir(parents=True)
    engine.program.write_bytes(b"")
    state = {"complete": True, "recipe": native.recipe(DOCKER), "layers": {}}
    (folder / native.MANIFEST).write_text(json.dumps(state), encoding="utf-8")
    return engine


# -- which engine ---------------------------------------------------


def test_windows_runs_its_own_engine_once_installed(project, tmp_path):
    engine = installed_engine(tmp_path / "engine")
    launcher = default_launcher(project, platform="win32", engine=lambda: engine)
    assert isinstance(launcher, NativeLauncher) and launcher.note is None


def test_windows_without_the_engine_uses_docker_and_says_so(project, tmp_path):
    for found in (None, NativeEngine(tmp_path / "half-installed")):
        launcher = default_launcher(project, platform="win32", engine=lambda f=found: f)
        assert isinstance(launcher, ContainerLauncher)
        assert "fullcast engine install" in launcher.note


def test_docker_stays_a_choice_on_windows(project, tmp_path):
    engine = installed_engine(tmp_path / "engine")
    chosen = with_runtime(project, "docker")
    launcher = default_launcher(chosen, platform="win32", engine=lambda: engine)
    assert isinstance(launcher, ContainerLauncher) and launcher.note is None


def test_native_never_falls_back(project):
    chosen = with_runtime(project, "native")
    with pytest.raises(EngineError, match="fullcast engine install"):
        default_launcher(chosen, platform="win32", engine=lambda: None)
    with pytest.raises(EngineError, match="for Windows"):
        default_launcher(chosen, platform="linux", engine=lambda: None)


def test_other_systems_run_docker(project):
    launcher = default_launcher(project, platform="linux", engine=lambda: pytest.fail("asked"))
    assert isinstance(launcher, ContainerLauncher) and launcher.note is None


def test_another_runtime_is_refused(project):
    with pytest.raises(FullcastError, match="runtime"):
        with_runtime(project, "wsl")


def test_a_session_says_the_note_of_its_launcher_once(project, capsys):
    launcher = ContainerLauncher(project)
    launcher.note = "Docker is used meanwhile"
    with WorkerSession(project, "vol01", launcher=launcher):
        pass
    assert capsys.readouterr().err.count("note: Docker is used meanwhile") == 1


# -- the worker's command ---------------------------------------------------


def test_the_command_names_every_folder(project, tmp_path):
    engine = installed_engine(tmp_path / "engine")
    argv = NativeLauncher(project, engine, files=DOCKER).argv(external=[], heartbeat_timeout=60)
    assert argv[:4] == [str(engine.program), "-I", "-X", "utf8"]
    assert Path(argv[4]).is_file()
    assert argv[5:] == [
        "--engine", str(engine.folder), "--files", str(DOCKER), "--models", str(engine.models),
        "--root", str(project.root), "--heartbeat-timeout", "60",
    ]  # fmt: skip


def test_an_engine_of_another_version_still_runs_with_a_note(project, tmp_path):
    engine = installed_engine(tmp_path / "engine")
    (engine.folder / native.MANIFEST).write_text('{"complete": true, "recipe": "old"}')
    launcher = NativeLauncher(project, engine, files=DOCKER)
    assert "fullcast engine install" in launcher.note


ANSWERS = """
import json, os, sys
sys.path[:0] = {path!r}
from fullcast.worker import main, native
def answer(argv):
    from fullcast.engine import nano
    from fullcast.worker import models
    said = dict(argv=argv, models=str(models.MODELS_DIR), files=str(models.IMAGE_DIR),
                patches=str(nano.IMAGE_DIR), native=models.NATIVE,
                trainer=os.environ["FULLCAST_LORA_TRAINER"],
                cuda=os.environ["PATH"].split(os.pathsep)[0])
    print(json.dumps(said))
main.main = answer
native.main(sys.argv[1:])
"""


def test_the_worker_finds_the_folders_it_is_given(tmp_path):
    engine, files, models = tmp_path / "engine", tmp_path / "files", tmp_path / "models"
    code = ANSWERS.format(path=[str(ROOT / "src")])
    done = subprocess.run(
        [sys.executable, "-c", code, "--engine", str(engine), "--files", str(files), "--models",
         str(models), "--root", "x"],
        capture_output=True, text=True, check=True,
    )  # fmt: skip
    said = json.loads(done.stdout)
    assert said == {
        "argv": ["--root", "x"], "models": str(models), "files": str(files),
        "patches": str(files), "native": True, "trainer": str(engine / "voxcpm-train"),
        "cuda": str(engine / "python" / "Lib" / "site-packages" / "torch" / "lib"),
    }  # fmt: skip


CRASHES = """
import os, subprocess, sys
sys.path[:0] = {path!r}
from fullcast.worker import native
job = native.end_together()
child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"],
                         stdout=subprocess.PIPE)
os.write(1, (str(child.pid) + "\\n").encode())
sys.stdin.readline()
os._exit(3)
"""


@pytest.mark.skipif(sys.platform != "win32", reason="a Windows job")
def test_what_the_worker_started_ends_with_it():
    code = CRASHES.format(path=[str(ROOT / "src")])
    worker = subprocess.Popen([sys.executable, "-c", code], stdin=subprocess.PIPE,
                              stdout=subprocess.PIPE, text=True)  # fmt: skip
    child = int(worker.stdout.readline())
    assert alive(child)
    worker.communicate("crash\n", timeout=20)
    assert worker.returncode == 3
    assert wait_dead(child)


def test_a_log_without_a_reader_does_not_stop_the_worker_from_ending(monkeypatch):
    from fullcast.worker.log import say

    class Closed:
        def write(self, text):
            raise OSError(22, "Invalid argument")

    monkeypatch.setattr(sys, "stderr", Closed())
    say("worker: exiting (input closed)")


def test_the_guard_knows_the_engine_by_its_name():
    luid = "luid_0x00000000_0x0000ABCD"
    rows = gpu_activity.CounterSample(
        engine={f"pid_7_{luid}_phys_0_eng_0_engtype_3D": 90.0},
        memory={f"pid_7_{luid}_phys_0": 9e9},
        names={7: native.PROGRAM},
        nvidia=frozenset({(0, 0xABCD)}),
    )
    reading = gpu_activity.parse_counters(rows, gpu_activity.WindowsProbe.OWN)
    assert [p.name for p in reading.own] == [native.PROGRAM] and not reading.processes


# -- the same engine ---------------------------------------------------


def pins(path: Path) -> dict[str, str]:
    found = re.finditer(r"^([A-Za-z0-9._-]+)==([^\s;]+)", path.read_text(encoding="utf-8"), re.M)
    return {re.sub(r"[-_.]+", "-", m[1]).lower(): m[2] for m in found}


def test_the_windows_lock_holds_what_the_image_asks_for():
    lock = pins(DOCKER / "windows" / "requirements.lock")
    for name, version in pins(DOCKER / "requirements.in").items():
        assert lock[name] == version, name
    assert lock["torch"] == lock["torchaudio"] == "2.8.0+cu128"
    assert lock["triton-windows"].startswith("3.4.0")
    assert "flash-attn" not in lock


def test_the_windows_pieces_stay_out_of_the_engines_identity():
    """A take made by one engine stays valid for the other."""
    named = {p.stem for p in (DOCKER / "patches").glob("*.patch")}
    assert named == set(settings.ENGINE_PATCHES)
    for path in (DOCKER / "windows").glob("*.patch"):
        assert path.stem not in settings.ENGINE_IDENTITY


# -- installing ---------------------------------------------------

RUNNER = "nanovllm_voxcpm/engine/model_runner.py"


def original(patch: Path) -> dict[str, str]:
    """A file on which ``patch`` applies: its context and removed lines, at their places."""
    files: dict[str, list[str]] = {}
    name, at = "", 0
    for line in patch.read_text(encoding="utf-8").splitlines():
        if line.startswith("+++ b/"):
            name = line[6:].split("\t")[0]
            files[name] = []
        elif line.startswith("@@"):
            at = int(re.match(r"@@ -(\d+)", line)[1]) - 1
            files[name] += [f"# {n}" for n in range(len(files[name]), at)]
        elif name and not line.startswith("+"):
            files[name].append(line[1:])
    return {n: "\n".join(lines) + "\n" for n, lines in files.items()}


class FakeTools:
    """Stands in for uv and for the engine's Python."""

    def __init__(self, base: Path) -> None:
        self.python = base / "uv-python"
        (self.python / "Lib").mkdir(parents=True)
        (self.python / "python.exe").write_bytes(b"python")
        (self.python / "Lib" / "EXTERNALLY-MANAGED").write_text("uv")
        self.calls: list[list[str]] = []
        self.load_code = 0

    def __call__(self, args, **kwargs):
        args = [str(a) for a in args]
        self.calls.append(args)
        out, code = "", 0
        if args[:3] == ["uv", "python", "find"]:
            out = str(self.python / "python.exe") + "\n"
        elif args[:3] == ["uv", "pip", "install"] and "--target" in args:
            Path(args[args.index("--target") + 1]).mkdir(parents=True)
        elif args[:3] == ["uv", "pip", "install"]:
            python = Path(args[args.index("--python") + 1]).parent
            assert not (python / "Lib" / "EXTERNALLY-MANAGED").exists()
            for patch in DOCKER.glob("*/*.patch"):
                for name, text in original(patch).items():
                    path = python / "Lib" / "site-packages" / name
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_text(text, encoding="utf-8", newline="\n")
        elif "-c" in args:
            code = self.load_code
        elif any(a.endswith("fetch_trainer.py") for a in args):
            Path(args[-1]).mkdir()
        return subprocess.CompletedProcess(args, code, stdout=out)

    def installs(self) -> list[str]:
        """The locks installed, in order."""
        return [Path(c[-1]).name for c in self.calls if c[:3] == ["uv", "pip", "install"]]


@pytest.fixture
def tools(tmp_path):
    return FakeTools(tmp_path)


def install(folder, tools, *layers):
    return native.install(folder, layers, files=DOCKER, run=tools, out=lambda line: None)


def test_an_install_patches_checks_and_names_the_engine(tools, tmp_path):
    engine = install(tmp_path / "engine", tools)
    assert engine.installed() and engine.up_to_date(DOCKER)
    assert engine.program.read_bytes() == b"python"
    site = engine.python / "Lib" / "site-packages"
    runner = (site / RUNNER).read_text(encoding="utf-8")
    assert "dynamo_mod.config.disable = True" in runner and "enforce_eager = True" not in runner
    assert (site / "flash_attn.py").is_file()
    assert machine.engine_folder() == engine.folder == native.machine_engine().folder
    (packages,) = [c for c in tools.calls if c[:3] == ["uv", "pip", "install"]]
    assert "--require-hashes" in packages and "--no-deps" in packages


def test_a_second_install_only_adds_what_is_missing(tools, tmp_path):
    install(tmp_path / "engine", tools)
    tools.calls.clear()
    engine = install(tmp_path / "engine", tools, "structure-model")
    assert tools.installs() == ["requirements-structure.lock"]
    tools.calls.clear()
    install(tmp_path / "engine", tools)  # a layer once chosen stays
    assert tools.installs() == [] and engine.installed()
    assert list(engine.manifest()["layers"]) == ["structure-model"]


def test_an_update_cut_short_keeps_the_layers_chosen(tools, tmp_path):
    engine = install(tmp_path / "engine", tools, "structure-model")
    state = engine.manifest() | {"recipe": "another version"}
    (engine.folder / native.MANIFEST).write_text(json.dumps(state), encoding="utf-8")
    tools.load_code = 1
    with pytest.raises(EngineError):
        install(engine.folder, tools)
    assert not engine.installed() and list(engine.manifest()["layers"]) == ["structure-model"]


def test_an_engine_whose_packages_do_not_load_is_not_used(tools, tmp_path):
    tools.load_code = 1
    with pytest.raises(EngineError, match="do not load"):
        install(tmp_path / "engine", tools)
    assert not NativeEngine(tmp_path / "engine").installed()
    assert machine.engine_folder() is None
    tools.load_code = 0
    assert install(tmp_path / "engine", tools).installed()  # the same command goes on


def test_a_folder_holding_something_else_is_left_alone(tools, tmp_path):
    folder = tmp_path / "documents"
    folder.mkdir()
    (folder / "letter.txt").write_text("mine")
    with pytest.raises(EngineError, match="something else"):
        install(folder, tools)
    assert [p.name for p in folder.iterdir()] == ["letter.txt"] and tools.calls == []


def test_a_patch_that_does_not_apply_changes_nothing(tmp_path):
    patch = DOCKER / "windows" / "nanovllm-windows-graphs.patch"
    ((name, text),) = original(patch).items()
    path = tmp_path / name
    path.parent.mkdir(parents=True)
    path.write_text("# one line more\n" + text, encoding="utf-8", newline="\n")
    before = path.read_bytes()
    with pytest.raises(EngineError, match="does not apply"):
        native.apply_patch(patch.read_text(encoding="utf-8"), tmp_path)
    assert path.read_bytes() == before


def test_a_patched_file_leaves_uvs_cached_copy_as_published(tmp_path):
    patch = DOCKER / "windows" / "nanovllm-windows-graphs.patch"
    ((name, text),) = original(patch).items()
    cached, path = tmp_path / "cached.py", tmp_path / name
    cached.write_text(text, encoding="utf-8", newline="\n")
    path.parent.mkdir(parents=True)
    path.hardlink_to(cached)
    native.apply_patch(patch.read_text(encoding="utf-8"), tmp_path)
    assert cached.read_text(encoding="utf-8") == text != path.read_text(encoding="utf-8")


def test_the_engine_folder_keeps_the_guards_settings():
    machine.set_guard(True)
    machine.set_engine_folder(Path("D:/engine"))
    assert machine.guard_enabled() is True
    assert machine.engine_folder() == Path("D:/engine")
    machine.set_guard(False)
    assert machine.engine_folder() == Path("D:/engine")


def test_the_wheel_carries_what_the_installation_reads():
    import tomllib

    config = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    carried = config["tool"]["hatch"]["build"]["targets"]["wheel"]["force-include"]
    for source, target in carried.items():
        assert (ROOT / source).exists() and target == source.replace(
            "docker/", "fullcast/engine_files/"
        )
    needed = {"docker/patches", "docker/windows", "docker/pinned_models.py"}
    needed |= {"docker/fetch_trainer.py", "docker/voxcpm-trainer.sha256"}
    needed |= {f"docker/{lock}" for _, lock, _ in native.LAYERS.values()}
    assert set(carried) == needed


def test_the_lock_tool_and_the_installation_use_the_same_index():
    tool = (ROOT / "tools" / "lock_engine_requirements.py").read_text(encoding="utf-8")
    assert f'TORCH_INDEX = "{native.TORCH_INDEX}"' in tool
