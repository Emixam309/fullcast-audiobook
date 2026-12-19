"""The route table of the page's API: ``@route(method, pattern)``, JSON in and out.

A pattern is a path of fixed segments and ``<name>`` parameters, such as
``/api/volumes/<volume>/takes``. A parameter matches one segment of ASCII letters, digits,
``_``, ``.`` and ``-`` (not ``.`` or ``..`` alone): nothing that a file system could read as
a path. The path is matched as sent, never decoded, so ``%2F`` or ``%5C`` never match.

A handler takes a ``Request`` and returns a JSON value (sent with 200) or a ``Reply``
(another status). It raises ``ApiError(status, code)`` to refuse: the response is then
``{"error": code}``, a fixed token the page turns into a sentence. No free text, no path and
no traceback ever leaves the server.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from fullcast.ui.server import App

METHODS = ("GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS")
_PARAM = re.compile(r"<([a-z_][a-z0-9_]*)>")
_SEGMENT = r"[A-Za-z0-9_.-]{1,128}"
_CODE = re.compile(r"[a-z][a-z0-9_]{0,47}")


class ApiError(Exception):
    """A refusal: an HTTP status and a fixed lowercase code such as ``not_found``."""

    def __init__(self, status: int, code: str, *, allow: tuple[str, ...] = ()) -> None:
        if not _CODE.fullmatch(code):
            raise ValueError(f"error code must match {_CODE.pattern!r}")
        super().__init__(code)
        self.status = status
        self.code = code
        self.allow = allow


@dataclass(frozen=True)
class Reply:
    """A JSON body sent with a status other than 200."""

    status: int
    body: Any


@dataclass
class Request:
    """What a handler receives. ``body`` is the parsed JSON of a POST (None otherwise)."""

    app: App
    method: str
    path: str
    params: dict[str, str] = field(default_factory=dict)
    query: dict[str, str] = field(default_factory=dict)
    body: Any = None

    @property
    def project(self) -> Any:
        return self.app.project


Handler = Callable[[Request], Any]


@dataclass(frozen=True)
class _Route:
    method: str
    pattern: str
    regex: re.Pattern[str]
    handler: Handler


def _compile(pattern: str) -> re.Pattern[str]:
    if not pattern.startswith("/api/"):
        raise ValueError("an API route starts with /api/")
    parts = []
    names: set[str] = set()
    for segment in pattern.split("/")[1:]:
        match = _PARAM.fullmatch(segment)
        if match:
            name = match.group(1)
            if name in names:
                raise ValueError(f"parameter {name!r} appears twice")
            names.add(name)
            parts.append(f"(?P<{name}>{_SEGMENT})")
        elif re.fullmatch(r"[a-z0-9_-]+", segment):
            parts.append(re.escape(segment))
        else:
            raise ValueError(f"invalid segment {segment!r} in {pattern!r}")
    return re.compile("/" + "/".join(parts))


class Router:
    """Routes by method and pattern. One instance, ``ROUTER``, serves the page."""

    def __init__(self) -> None:
        self._routes: list[_Route] = []

    def route(self, method: str, pattern: str) -> Callable[[Handler], Handler]:
        """Decorator: ``@route("GET", "/api/volumes/<volume>")``."""
        method = method.upper()
        if method not in METHODS or method == "HEAD":
            raise ValueError(f"unsupported method {method!r}")
        regex = _compile(pattern)

        def register(handler: Handler) -> Handler:
            for existing in self._routes:
                if existing.method == method and existing.pattern == pattern:
                    if existing.handler is handler:
                        return handler
                    raise ValueError(f"{method} {pattern} is already registered")
            self._routes.append(_Route(method, pattern, regex, handler))
            return handler

        return register

    def patterns(self) -> list[tuple[str, str]]:
        """Every ``(method, pattern)`` registered."""
        return [(r.method, r.pattern) for r in self._routes]

    def match(self, method: str, path: str) -> tuple[Handler, dict[str, str]]:
        """The handler and parameters for a request; ``ApiError`` 404 or 405 otherwise."""
        allowed: list[str] = []
        lookup = "GET" if method == "HEAD" else method
        for item in self._routes:
            found = item.regex.fullmatch(path)
            if found is None:
                continue
            params = found.groupdict()
            if any(set(value) == {"."} for value in params.values()):
                continue
            if item.method == lookup:
                return item.handler, params
            allowed.append(item.method)
        if allowed:
            raise ApiError(405, "method_not_allowed", allow=tuple(sorted(set(allowed))))
        raise ApiError(404, "not_found")


ROUTER = Router()
route = ROUTER.route
