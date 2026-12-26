"""The engine on Windows without Docker: installing it, finding it, starting its worker.

The engine folder
-----------------
One per machine, made by ``fullcast engine install`` and named in the machine's settings
(``fullcast.machine``)::

    <folder>/engine.json            what was installed, written last
    <folder>/python/                a Python of its own holding every package of the lock
    <folder>/python/fullcast-engine.exe   that Python under a name of its own
    <folder>/layers/<name>/         the optional layers asked for
    <folder>/voxcpm-train/          the official training code
    <folder>/models/                the model cache (unless ``[gpu] model_cache`` names one)
    <folder>/cache/                 uv's cache, linked with the packages (no space of its own)

The worker, and every process it starts, runs under the name ``fullcast-engine.exe``: that is
how the GPU guard knows our own use of the card from another program's.

The same engine
---------------
The packages are those of the engine image, at the same versions but where Windows has none
(``docker/windows/requirements.lock``), with the same patches. Two things are Windows' own: the
attention of flash-attn, which has no wheel there, is computed by PyTorch
(``docker/windows/flash_attn.py``), and the CUDA graphs that the published engine turns off on
Windows are left on (``docker/windows/*.patch``). They are left out of the engine's identity
(``engine.settings.ENGINE_IDENTITY``) on purpose: a take made by one engine stays valid for the
other, so that changing engine makes no take again.

Which engine runs
-----------------
``[gpu] runtime`` in ``project.toml``: ``auto`` (the default), ``native`` or ``docker``. ``auto`` is
the native engine on Windows once it is installed, Docker everywhere else; on a Windows machine
where it is not installed, Docker is used and a line says so.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import fullcast
from fullcast import machine
from fullcast.container import ContainerLauncher, Launcher, worker_args
from fullcast.project import Project
from fullcast.spoilers import FullcastError, atomic_write_text

PROGRAM = "fullcast-engine.exe"
MANIFEST = "engine.json"
PYTHON_VERSION = "3.11"  # the engine image's
# The PyTorch builds for CUDA 12.8 (tools/lock_engine_requirements.py names the same index).
TORCH_INDEX = "https://download.pytorch.org/whl/cu128"
# Raise it when the folder is laid out otherwise: an older engine is then said to be out of date.
LAYOUT = 1
DISK_GB = 15  # the packages (8 GB) and the models (6 GB)

# option of ``fullcast engine install`` -> (folder under layers/, its lock, sources built)
LAYERS: dict[str, tuple[str, str, tuple[str, ...]]] = {
    "separator-roformer": ("separator-roformer", "requirements-roformer.lock", ()),
    "structure-model": (
        "structure-model",
        "requirements-structure.lock",
        ("antlr4-python3-runtime",),
    ),
}
# What the engine must be able to import, as the engine image checks when it is built.
CHECK = (
    "import torch, triton; assert torch.__version__ == '2.8.0+cu128', torch.__version__; "
    "import nanovllm_voxcpm, flash_attn, faster_whisper, speechbrain, librosa, soundfile, "
    "pyloudnorm, demucs, beat_this, argbind, datasets, tensorboardX, matplotlib"
)

Run = Callable[..., Any]


class EngineError(FullcastError):
    """The native engine cannot be installed or used."""


def engine_files() -> Path:
    """The engine's recipe: inside the installed package, else the clone's ``docker/``."""
    package = Path(fullcast.__file__).resolve().parent
    inside = package / "engine_files"
    return inside if inside.is_dir() else package.parents[1] / "docker"


def _content(path: Path) -> bytes:
    return path.read_bytes().replace(b"\r\n", b"\n")


def recipe(files: Path) -> str:
    """What the installed packages are made from, as one hash."""
    digest = hashlib.sha256(f"layout {LAYOUT}\n".encode())
    names = ["windows/requirements.lock", "windows/flash_attn.py"]
    names += sorted(p.relative_to(files).as_posix() for p in files.glob("*/*.patch"))
    for name in names:
        digest.update(f"{name}\n".encode() + _content(files / name))
    return digest.hexdigest()


def _sha(path: Path) -> str:
    return hashlib.sha256(_content(path)).hexdigest()


@dataclass(frozen=True)
class NativeEngine:
    """The engine installed in ``folder``."""

    folder: Path

    @property
    def python(self) -> Path:
        return self.folder / "python"

    @property
    def program(self) -> Path:
        return self.python / PROGRAM

    @property
    def models(self) -> Path:
        return self.folder / "models"

    def layer(self, name: str) -> Path:
        return self.folder / "layers" / name

    def manifest(self) -> dict[str, Any]:
        try:
            data = json.loads((self.folder / MANIFEST).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return data if isinstance(data, dict) else {}

    def installed(self) -> bool:
        return self.manifest().get("complete") is True and self.program.is_file()

    def up_to_date(self, files: Path) -> bool:
        return self.manifest().get("recipe") == recipe(files)


def machine_engine() -> NativeEngine | None:
    """The engine named in the machine's settings, installed or not."""
    folder = machine.engine_folder()
    return NativeEngine(folder) if folder is not None else None


# -- starting the worker -------------------------------------------------------------------------


class NativeLauncher:
    """Runs the worker with the Windows engine, as a plain process."""

    start_failure = (
        "could not start the worker of the Windows engine: run fullcast engine status, then "
        "fullcast engine install again if it asks for it"
    )

    def __init__(
        self, project: Project, engine: NativeEngine, *, files: Path | None = None
    ) -> None:
        self.project = project
        self.engine = engine
        self.files = files or engine_files()
        self.note: str | None = None
        if not engine.up_to_date(self.files):
            self.note = (
                "the Windows engine was installed by another version of fullcast: run "
                "fullcast engine install to bring it up to date"
            )

    def argv(self, *, external: Sequence[Path], heartbeat_timeout: float) -> list[str]:
        models = self.project.gpu.model_cache or self.engine.models
        # -I: nothing of the user's own Python settings or packages; utf8, as in the image
        return [
            str(self.engine.program), "-I", "-X", "utf8",
            str(Path(fullcast.__file__).resolve().parent / "worker" / "native.py"),
            "--engine", str(self.engine.folder),
            "--files", str(self.files),
            "--models", str(models),
            *worker_args(str(self.project.root), heartbeat_timeout),
        ]  # fmt: skip

    def external_path(self, index: int, path: Path) -> str:
        return path.as_posix()

    def cleanup(self) -> None:
        """Nothing outlives the process, which ``WorkerProcess`` ends with all it started."""


NOT_INSTALLED = (
    "the Windows engine is not installed on this machine: run fullcast engine install "
    "(docs/developing/engine.md, section 4)"
)


def default_launcher(
    project: Project,
    *,
    platform: str = sys.platform,
    engine: Callable[[], NativeEngine | None] = machine_engine,
) -> Launcher:
    """The launcher ``[gpu] runtime`` asks for (see the module docstring)."""
    runtime = project.gpu.runtime
    if runtime == "docker" or (runtime == "auto" and platform != "win32"):
        return ContainerLauncher(project)
    if platform != "win32":
        raise EngineError(
            '[gpu] runtime = "native" is for Windows: on this system the engine runs in Docker'
        )
    found = engine()
    if found is not None and found.installed():
        return NativeLauncher(project, found)
    if runtime == "native":
        raise EngineError(NOT_INSTALLED)
    launcher = ContainerLauncher(project)
    launcher.note = NOT_INSTALLED + "; Docker is used meanwhile"
    return launcher


# -- installing ----------------------------------------------------------------------------------

_HUNK = re.compile(r"@@ -(\d+)(?:,(\d+))? \+\d+(?:,(\d+))? @@")


def apply_patch(text: str, site: Path) -> list[str]:
    """Apply a unified diff under ``site``, exactly (no offset, no fuzz); the files changed.

    Each file is written beside then put in place: a package installed by uv shares its files
    with uv's cache, which must stay as published."""
    changed: list[str] = []
    lines = text.splitlines()
    at = 0
    while at < len(lines):
        if not lines[at].startswith("+++ b/"):
            at += 1
            continue
        name = lines[at][len("+++ b/") :].split("\t")[0].strip()
        at += 1
        target = site / name
        try:
            old = target.read_text(encoding="utf-8").splitlines()
        except OSError:
            raise EngineError("a file to patch is missing from the engine: " + name) from None
        new: list[str] = []
        taken = 0
        while at < len(lines) and (match := _HUNK.match(lines[at])):
            start, count, length = int(match[1]) - 1, int(match[2] or 1), int(match[3] or 1)
            at += 1
            before, after = [], []
            while at < len(lines) and (len(before) < count or len(after) < length):
                mark, body = lines[at][:1], lines[at][1:]
                if mark in (" ", "", "-"):
                    before.append(body)
                if mark in (" ", "", "+"):
                    after.append(body)
                at += 1
            if old[start : start + count] != before:
                raise EngineError("a patch of the engine does not apply to " + name)
            new += old[taken:start] + after
            taken = start + count
        atomic_write_text(target, "\n".join(new + old[taken:]) + "\n")
        changed.append(name)
    if not changed:
        raise EngineError("a patch of the engine changes no file")
    return changed


def _uv(
    run: Run, args: Sequence[str], env: dict[str, str], capture: bool = False
) -> subprocess.CompletedProcess[str]:
    try:
        return run(
            ["uv", *args], env=env, check=True, text=True,
            stdout=subprocess.PIPE if capture else None,
        )  # fmt: skip
    except FileNotFoundError:
        raise EngineError(
            "uv was not found: install it first (docs/developing/engine.md, section 1)"
        ) from None
    except subprocess.CalledProcessError as error:
        raise EngineError(
            f"uv failed (exit code {int(error.returncode)}): its message is above; run the same "
            "command again once it is dealt with, what was downloaded is kept"
        ) from None


def _find_python(run: Run, env: dict[str, str]) -> Path:
    """A Python of uv's own (these can be copied anywhere), fetched if there is none."""
    find = ["python", "find", "--managed-python", "--no-python-downloads", PYTHON_VERSION]
    try:
        found = _uv(run, find, env, capture=True).stdout
    except EngineError:
        _uv(run, ["python", "install", PYTHON_VERSION, "--no-bin", "--no-registry"], env)
        found = _uv(run, find, env, capture=True).stdout
    return Path(found.strip()).resolve().parent


def _copy_python(source: Path, target: Path) -> None:
    shutil.copytree(source, target)
    (target / "Lib" / "EXTERNALLY-MANAGED").unlink(missing_ok=True)  # this copy is ours
    shutil.copy2(target / "python.exe", target / PROGRAM)


def _pip(
    run: Run, engine: NativeEngine, env: dict[str, str], lock: Path, built: Sequence[str],
    *extra: str,
) -> None:  # fmt: skip
    """Install a lock, each package checked against its hash; only ``built`` come as sources."""
    args = [
        "pip", "install", "--no-config", "--python", str(engine.python / "python.exe"),
        "--no-deps", "--require-hashes", "--no-build-isolation", "--only-binary", ":all:",
    ]  # fmt: skip
    for name in built:
        args += ["--no-binary", name]
    _uv(run, [*args, *extra, "-r", str(lock)], env)


def _trainer_whole(folder: Path, manifest: Path) -> bool:
    """Whether every file of the training code is there and is the pinned one."""
    for line in manifest.read_text(encoding="utf-8").splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        digest, name = line.split(maxsplit=1)
        path = folder / name
        if not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest() != digest:
            return False
    return True


def _set_aside(folder: Path) -> None:
    """Remove a folder of the engine; a program still using it is said before anything goes."""
    if not folder.exists():
        return
    old = folder.with_name(folder.name + ".old")
    shutil.rmtree(old, ignore_errors=True)
    try:
        folder.rename(old)
    except OSError:
        raise EngineError(
            "the Windows engine is in use: wait for the work in progress to end, then run "
            "fullcast engine install again"
        ) from None
    shutil.rmtree(old, ignore_errors=True)


def install(
    folder: Path,
    layers: Sequence[str] = (),
    *,
    files: Path | None = None,
    run: Run = subprocess.run,
    out: Callable[[str], None] = print,
) -> NativeEngine:
    """Install the engine in ``folder``, or bring it up to date. What is already right is
    kept; the machine's settings name the folder only once everything is in place."""
    files = files or engine_files()
    folder = folder.resolve()
    engine = NativeEngine(folder)
    if folder.is_dir() and any(folder.iterdir()) and not (folder / MANIFEST).is_file():
        raise EngineError("{path} holds something else: name an empty folder", path=folder)
    folder.mkdir(parents=True, exist_ok=True)
    manifest = engine.manifest()
    chosen = {n: sha for n, sha in manifest.get("layers", {}).items() if n in LAYERS}
    layers = sorted({*layers, *chosen})
    # a layer once chosen stays, even when this installation is cut short
    state: dict[str, Any] = {"complete": False, "recipe": None, "layers": dict(chosen)}

    def record() -> None:
        atomic_write_text(folder / MANIFEST, json.dumps(state, indent=2) + "\n")

    env = {**os.environ, "UV_CACHE_DIR": str(folder / "cache")}
    wanted = recipe(files)
    if engine.up_to_date(files) and engine.program.is_file():
        state = {**manifest, "complete": False}
        out("Packages: already there")
    else:
        record()
        _set_aside(engine.python)
        out(f"Python {PYTHON_VERSION}: a copy for the engine")
        _copy_python(_find_python(run, env), engine.python)
        out("Packages: about 4 GB to download the first time, 8 GB on the disk")
        _pip(run, engine, env, files / "windows" / "requirements.lock", ("argbind",),
             "--extra-index-url", TORCH_INDEX, "--index-strategy", "unsafe-best-match")  # fmt: skip
        site = engine.python / "Lib" / "site-packages"
        shutil.copyfile(files / "windows" / "flash_attn.py", site / "flash_attn.py")
        for patch in sorted(files.glob("*/*.patch")):
            apply_patch(patch.read_text(encoding="utf-8"), site)
        out("Checking that the packages load (a minute or so)")
        checked = run([str(engine.program), "-I", "-X", "utf8", "-c", CHECK], check=False)
        if checked.returncode != 0:
            raise EngineError(
                "the packages of the Windows engine do not load: the reason is above. The "
                "Microsoft Visual C++ runtime (x64) may be missing (docs/developing/engine.md, "
                "section 4)"
            )
        state["recipe"] = wanted
        record()
    for name in layers:
        target, lock, built = LAYERS[name]
        sha = _sha(files / lock)
        if chosen.get(name) != sha or not engine.layer(target).is_dir():
            out(f"Optional layer: {name}")
            _set_aside(engine.layer(target))
            _pip(run, engine, env, files / lock, built, "--target", str(engine.layer(target)))
        state["layers"][name] = sha
        record()
    trainer, listed = folder / "voxcpm-train", files / "voxcpm-trainer.sha256"
    if not _trainer_whole(trainer, listed):
        out("Training code of the speech model")
        _set_aside(trainer)
        fetch = [str(engine.program), "-I", str(files / "fetch_trainer.py"), str(listed)]
        if run([*fetch, str(trainer)], check=False).returncode != 0:
            raise EngineError(
                "the training code could not be fetched: the reason is above; run the same "
                "command again, the rest is kept"
            )
    engine.models.mkdir(exist_ok=True)
    state["complete"] = True
    record()
    machine.set_engine_folder(folder)
    return engine


# -- fullcast engine -----------------------------------------------------------------------------


def _missing_audio_tools() -> list[str]:
    return [name for name in ("ffmpeg", "ffprobe") if shutil.which(name) is None]


def _audio_tools_line() -> str:
    missing = _missing_audio_tools()
    if not missing:
        return "ffmpeg: found"
    return (
        f"ffmpeg: {' and '.join(missing)} not found on the PATH; the Windows engine needs both "
        "(docs/developing/engine.md, section 4)"
    )


def _run_install(args: argparse.Namespace) -> int:
    if sys.platform != "win32":
        raise EngineError("this engine is for Windows: on this system the engine runs in Docker")
    known = machine_engine()
    if args.folder:
        folder = Path(args.folder)
    else:
        folder = known.folder if known is not None else Path.home() / "fullcast-engine"
    layers = [name for name in LAYERS if getattr(args, name.replace("-", "_"))]
    print(f"Windows engine: {folder}", flush=True)
    near = next(p for p in (folder.resolve(), *folder.resolve().parents) if p.exists())
    free = shutil.disk_usage(near).free / 1e9
    if known is None and free < DISK_GB:
        print(f"note: {free:.0f} GB free there; {DISK_GB} GB are needed with the models")
    install(folder, layers, out=lambda line: print(line, flush=True))
    print("Installed. The models are downloaded the first time each is needed.")
    print(_audio_tools_line())
    return 0


def _run_status(args: argparse.Namespace) -> int:
    project = None
    if args.project:
        project = Project.load(args.project)
    else:
        try:
            project = Project.find()
        except FullcastError:
            pass
    engine = machine_engine()
    if sys.platform != "win32":
        print("Windows engine: not for this system")
    elif engine is None or not engine.installed():
        where = f" ({engine.folder}: not complete)" if engine is not None else ""
        print(f"Windows engine: not installed{where}; fullcast engine install")
    else:
        dated = "" if engine.up_to_date(engine_files()) else ", to bring up to date"
        print(f"Windows engine: installed in {engine.folder}{dated}")
        layers = ", ".join(engine.manifest().get("layers", {})) or "none"
        print(f"Optional layers: {layers}")
        print(_audio_tools_line())
    if project is not None:
        launcher = default_launcher(project)
        name = "the Windows engine" if isinstance(launcher, NativeLauncher) else "Docker"
        print(f"This work runs on {name} ([gpu] runtime = {project.gpu.runtime})")
        if isinstance(launcher, NativeLauncher):
            print(f"Models: {project.gpu.model_cache or launcher.engine.models}")
    return 0


def _run_help(args: argparse.Namespace) -> int:
    args.engine_parser.print_help()
    return 0


def register(subparsers: Any) -> None:
    """Register ``fullcast engine``."""
    parser = subparsers.add_parser(
        "engine", help="the engine that runs on Windows without Docker: install it, look at it"
    )
    parser.set_defaults(handler=_run_help, engine_parser=parser)
    commands = parser.add_subparsers(dest="engine_command", metavar="<engine command>")
    installing = commands.add_parser("install", help="install the engine, or bring it up to date")
    installing.add_argument(
        "--folder", help="where (15 GB with the models); by default, the folder already used"
    )
    installing.add_argument(
        "--structure-model", action="store_true",
        help="also the optional structure model of music (its licence: docs/developing/engine.md)",
    )  # fmt: skip
    installing.add_argument(
        "--separator-roformer", action="store_true",
        help="also the optional second separator (docs/developing/engine.md says its licence)",
    )  # fmt: skip
    installing.set_defaults(handler=_run_install)
    status = commands.add_parser("status", help="what is installed, and which engine a work uses")
    status.add_argument("--project", help="the work's folder")
    status.set_defaults(handler=_run_status)
