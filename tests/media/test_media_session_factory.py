"""The "Sessions" convention: the session factory is taken from ``prepare`` at each call.

A module that keeps ``prepare.default_session`` or ``WorkerSession`` (a variable, a default
value of a function or a method, a class attribute) would escape ``fake_media_session.install``
and open a real Docker session in a test.
"""

from __future__ import annotations

import functools
import importlib
import importlib.util
import pkgutil
import types

import pytest

import fake_media_session
from fullcast import cli
from fullcast.session import WorkerSession
from media_builder import add_source, media_project

ALLOWED = {("fullcast.casting.prepare", "default_session")}


def _targets() -> tuple[object, ...]:
    from fullcast.casting import prepare

    return (prepare.default_session, WorkerSession)


def _held(value: object, targets: tuple[object, ...]) -> bool:
    """The object itself, or a ``functools.partial`` of it (at any depth)."""
    while isinstance(value, functools.partial):
        if any(value is target for target in targets):
            return True
        value = value.func
    return any(value is target for target in targets)


def _function(value: object) -> types.FunctionType | None:
    if isinstance(value, staticmethod | classmethod):
        value = value.__func__
    return value if isinstance(value, types.FunctionType) else None


def _defaults_hold(function: types.FunctionType, targets: tuple[object, ...]) -> bool:
    values = [*(function.__defaults__ or ()), *(function.__kwdefaults__ or {}).values()]
    return any(_held(value, targets) for value in values)


def stray_references(modules) -> list[str]:
    """Every place of ``modules`` that keeps the very function
    ``fullcast.casting.prepare.default_session`` or the class ``WorkerSession``."""
    targets = _targets()
    found = []
    for module in modules:
        name = module.__name__
        for variable, value in vars(module).items():
            if _held(value, targets):
                if (name, variable) not in ALLOWED:
                    found.append(f"{name}.{variable}")
                continue
            function = _function(value)
            if function is not None and function.__module__ == name:
                if _defaults_hold(function, targets):
                    found.append(f"{name}.{variable}()")
                continue
            if isinstance(value, type) and value.__module__ == name:
                for attribute, item in vars(value).items():
                    method = _function(item)
                    if _held(item, targets):
                        found.append(f"{name}.{value.__name__}.{attribute}")
                    elif method is not None and _defaults_hold(method, targets):
                        found.append(f"{name}.{value.__name__}.{attribute}()")
    return found


def _modules(package: str) -> list[types.ModuleType]:
    root = importlib.import_module(package)
    found = [root]
    for info in pkgutil.walk_packages(root.__path__, prefix=f"{package}."):
        found.append(importlib.import_module(info.name))
    return found


def test_no_module_of_media_casting_or_scout_keeps_the_factory_or_the_session_class():
    packages = ["fullcast.media", "fullcast.casting"]
    if importlib.util.find_spec("fullcast.scout") is not None:
        packages.append("fullcast.scout")
    modules = [module for package in packages for module in _modules(package)]
    assert "fullcast.media.commands" in {module.__name__ for module in modules}
    assert stray_references(modules) == []


def _module(name: str, source: str) -> types.ModuleType:
    module = types.ModuleType(name)
    exec(source, module.__dict__)  # noqa: S102 - a module written by the test itself
    return module


@pytest.mark.parametrize(
    ("source", "where"),
    [
        ("from fullcast.casting.prepare import default_session\n", "fake_mod.default_session"),
        (
            "from fullcast.casting import prepare as cast_prepare\n"
            "def f(session=cast_prepare.default_session):\n    pass\n",
            "fake_mod.f()",
        ),
        (
            "from fullcast.casting import prepare as cast_prepare\n"
            "def f(*, session=cast_prepare.default_session):\n    pass\n",
            "fake_mod.f()",
        ),
        (
            "from fullcast.casting import prepare\n"
            "class Runner:\n    factory = prepare.default_session\n",
            "fake_mod.Runner.factory",
        ),
        (
            "from fullcast.casting import prepare\n"
            "class Runner:\n    session = prepare.default_session()\n",
            "fake_mod.Runner.session",
        ),
        (
            "from fullcast.casting import prepare\n"
            "class Runner:\n    def run(self, *, session=prepare.default_session()):\n"
            "        pass\n",
            "fake_mod.Runner.run()",
        ),
        (
            "import functools\nfrom fullcast.casting import prepare\n"
            "factory = functools.partial(prepare.default_session)\n",
            "fake_mod.factory",
        ),
        (
            "import functools\nfrom fullcast.casting import prepare\n"
            "def f(session=functools.partial(prepare.default_session)):\n    pass\n",
            "fake_mod.f()",
        ),
        (
            "import functools\nfrom fullcast.casting import prepare\n"
            "class Runner:\n    factory = functools.partial(prepare.default_session)\n",
            "fake_mod.Runner.factory",
        ),
    ],
    ids=[
        "import-by-name",
        "default",
        "keyword-default",
        "class-function",
        "class-session",
        "method-default",
        "partial-variable",
        "partial-default",
        "partial-attribute",
    ],  # fmt: skip
)
def test_the_guard_names_each_kind_of_stray_reference(source, where):
    assert stray_references([_module("fake_mod", source)]) == [where]


def test_the_guard_leaves_a_partial_of_another_function():
    source = (
        "import functools\nfrom fullcast.casting import prepare\n"
        "factory = functools.partial(prepare.slug)\n"
        "def f(session=functools.partial(prepare.slug)):\n    pass\n"
        "class Runner:\n    factory = functools.partial(prepare.slug)\n"
    )
    assert stray_references([_module("fake_mod", source)]) == []


def test_the_guard_leaves_a_module_that_takes_the_factory_at_each_call():
    source = (
        "from fullcast.casting import prepare\n"
        "def f(session=None):\n    return session or prepare.default_session()\n"
    )
    assert stray_references([_module("fake_mod", source)]) == []


def test_under_install_media_add_opens_a_fake_media_session(tmp_path, monkeypatch, capsys):
    sessions = fake_media_session.install(monkeypatch)
    project = media_project(tmp_path)
    folder = add_source(project, name="shown", codes=("e01",), volumes=(None,)).source("shown")
    code = cli.main(["media", "add", "serie-s1", str(folder.folder), "--project",
                     str(project.root)])  # fmt: skip
    capsys.readouterr()
    assert code == 0
    assert len(sessions.made) == 1
    assert isinstance(sessions.made[0], fake_media_session.FakeMediaSession)
    assert sessions.made[0].calls == ["media_probe"]


def test_under_install_a_real_worker_session_cannot_be_entered(tmp_path, monkeypatch):
    fake_media_session.install(monkeypatch)
    project = media_project(tmp_path)
    with pytest.raises(AssertionError):
        with WorkerSession(project, "vol00"):
            pass
