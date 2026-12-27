"""The page's local server: standard library only, ``127.0.0.1`` only, one token per run.

**Who may call.** Every request must name this server in ``Host`` (``127.0.0.1:<port>`` or
``localhost:<port>``: a page of another site that rebinds a name to this machine is
refused), and a request that carries an ``Origin`` (or a ``Sec-Fetch-Site: cross-site``)
from anywhere else is refused. ``/api/...`` needs the session token in the
``X-Fullcast-Token`` header; the token is drawn with ``secrets`` at launch and handed to the
page in the fragment of the address opened (``/#token=...``), which the browser never sends
to a server. An ``<audio>`` element cannot send a header, so ``/media/<id>`` takes a
**media key** in its query (``?k=...``) instead: a key derived from the token
(HMAC-SHA256 of a fixed label), never the token itself, so that an address of a sound (which
a browser may keep in its media cache or show in a menu) grants no more than listening to
the files this run listed. Both are compared in constant time (``hmac.compare_digest``).

**What it serves.** The page's own files (``static/``, read through
``importlib.resources``), the API routes of ``routing.ROUTER``, and the sounds of
``files.FileRegistry`` by opaque id, never a path sent by the page. A sound's response says
nothing of its source: no file name, no ``Last-Modified``, no ``ETag``.

**Every response** carries ``Cache-Control: no-store``, ``X-Content-Type-Options:
nosniff`` and a ``Content-Security-Policy`` that allows only this server's own scripts,
styles and media. Errors are JSON ``{"error": code}``: never a traceback, never a path.
An unexpected error is reported on the console (its traceback goes to ``build/private/``
when the work has a ``read_up_to`` boundary, as for the CLI).
"""

from __future__ import annotations

import contextlib
import dataclasses
import hashlib
import hmac
import importlib
import importlib.resources
import json
import math
import re
import secrets
import socket
import socketserver
import sys
import threading
import traceback
from collections.abc import Iterable, Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

from fullcast import filememo, spoilers
from fullcast.project import Project
from fullcast.spoilers import FullcastError
from fullcast.ui import files as media
from fullcast.ui.files import FileRegistry, RangeNotSatisfiable
from fullcast.ui.routing import ROUTER, ApiError, Reply, Request, Router

HOST = "127.0.0.1"
TOKEN_HEADER = "X-Fullcast-Token"
MEDIA_KEY_PARAM = "k"
MAX_BODY = 1 << 20
CSP = (
    "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self'; "
    "media-src 'self'; connect-src 'self'; base-uri 'none'; form-action 'none'; "
    "frame-ancestors 'none'"
)
SECURITY_HEADERS = (
    ("Cache-Control", "no-store"),
    ("X-Content-Type-Options", "nosniff"),
    ("Content-Security-Policy", CSP),
    ("Referrer-Policy", "no-referrer"),
    ("X-Frame-Options", "DENY"),
    ("Cross-Origin-Resource-Policy", "same-origin"),
    ("Cross-Origin-Opener-Policy", "same-origin"),
)
STATIC_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".svg": "image/svg+xml",
}
_STATIC_NAME = re.compile(r"[a-z0-9][a-z0-9_-]{0,63}\.(js|css|svg)")
# the modules whose ``@route`` handlers the server serves; each later tab adds its own
ROUTE_MODULES = (
    "fullcast.ui.routes",
    "fullcast.ui.follow",
    "fullcast.ui.requests_api",
    "fullcast.ui.takes_api",
    "fullcast.ui.voices_api",
    "fullcast.ui.all_voices_api",
    "fullcast.ui.music_api",
    "fullcast.ui.media_api",
    "fullcast.ui.bank_api",
)
_ADDRESS_IN_USE = {98, 48, 10048}  # EADDRINUSE on Linux, macOS, Windows
_ACCESS_DENIED = {13, 10013}  # EACCES; a port Windows keeps for itself


class UiError(FullcastError):
    """``fullcast ui`` cannot start (numbers and paths only)."""


def load_routes(modules: Iterable[str] = ROUTE_MODULES) -> None:
    for name in modules:
        importlib.import_module(name)


def static_files() -> dict[str, bytes]:
    """The page's files, by name, read from the installed package."""
    folder = importlib.resources.files("fullcast.ui").joinpath("static")
    found = {}
    for item in folder.iterdir():
        suffix = Path(item.name).suffix
        if item.is_file() and suffix in STATIC_TYPES:
            found[item.name] = item.read_bytes()
    return found


# what ``read_up_to`` reads while the project file cannot be read: no volume compares with it,
# so every volume is restricted and anything of no volume hidden (``spoilers.is_restricted``)
from fullcast.ui.views import UNREADABLE_BOUNDARY  # noqa: E402


def _config_stamp(path: Path) -> tuple[int, ...] | None:
    try:
        found = path.stat()
    except OSError:
        return None
    return found.st_size, found.st_mtime_ns, found.st_ctime_ns, found.st_ino


class ProjectFile:
    """The work as its ``project.toml`` says it **now**: read again when the file changes
    (size, times, file id), so that a ``read_up_to`` set, lowered or raised while the page is
    open applies to the next answer. A file that cannot be read or does not parse restricts
    every volume (the last settings read, with a boundary nothing compares with) until it
    can be read again: a change never opens what the boundary hid."""

    def __init__(self, project: Project) -> None:
        self._good = project
        self._current = project
        self._stamp = _config_stamp(project.config_path)
        self._lock = threading.Lock()

    def current(self) -> Project:
        stamp = _config_stamp(self._good.config_path)
        with self._lock:
            if stamp == self._stamp:
                return self._current
            try:
                if stamp is None:
                    raise FileNotFoundError(self._good.config_path)
                fresh = Project.load(self._good.root)
            except Exception:  # noqa: BLE001 - whatever the reason, fail closed
                fresh = dataclasses.replace(self._good, read_up_to=UNREADABLE_BOUNDARY)
            else:
                self._good = fresh
            self._stamp, self._current = stamp, fresh
            return fresh


class App:
    """What the handlers share: the work, the routes, the files and the secrets of the run."""

    def __init__(self, project: Project, router: Router, token: str) -> None:
        self.project_file = ProjectFile(project)
        self.router = router
        self.token = token
        self.media_key = hmac.new(token.encode(), b"fullcast media", hashlib.sha256).hexdigest()
        self.files = FileRegistry([project.root])
        self.static = static_files()
        self.port = 0
        self._kept: dict[tuple[str, ...], str] = {}
        # (path, volume, of the work) -> the file's stamp and the id it was listed under
        # (listed_media_url)
        self._listed: dict[tuple[str, str | None, bool], tuple[tuple[int, ...] | None, str]] = {}
        self._kept_lock = threading.Lock()
        # what each address was given for: (volume, anonymous); checked again at each play
        self._grants: dict[str, set[tuple[str | None, bool]]] = {}
        self.looked_at: str | None = None  # the volume last asked for
        self._answering = 0
        self._answering_lock = threading.Lock()

    @contextlib.contextmanager
    def busy(self) -> Iterator[None]:
        """A request of the API is being answered."""
        with self._answering_lock:
            self._answering += 1
        try:
            yield
        finally:
            with self._answering_lock:
                self._answering -= 1

    @property
    def answering(self) -> bool:
        """Whether a request of the API is being answered (``warmup`` gives way to it)."""
        return self._answering > 0

    @property
    def project(self) -> Project:
        """The work as its project file says it now (``ProjectFile``)."""
        return self.project_file.current()

    def _grant(self, file_id: str, volume: str | None, anonymous: bool) -> None:
        with self._kept_lock:
            self._grants.setdefault(file_id, set()).add((volume, anonymous))

    def may_serve(self, file_id: str) -> bool:
        """Whether an address given earlier still plays: its volume is still read (the
        boundary as it is now), or it was given for an anonymous request."""
        with self._kept_lock:
            grants = set(self._grants.get(file_id, ()))
        project = self.project
        return any(anonymous or not spoilers.is_hidden(project, volume)
                   for volume, anonymous in grants)  # fmt: skip

    def media_url(
        self,
        path: str | Path,
        *,
        volume: str | None,
        blind: bool = False,
        anonymous: bool = False,
    ) -> str | None:
        """The address the page plays ``path`` from; None for a volume past the boundary
        (and, with a boundary set, for a sound of no volume), unless ``anonymous``: only for
        a request the AI prepared as anonymous. ``blind``: an id of its own (``files``)."""
        if spoilers.is_hidden(self.project, volume) and not anonymous:
            return None
        file_id = self.files.register(path, blind=blind)
        self._grant(file_id, volume, anonymous)
        return f"/media/{file_id}?{MEDIA_KEY_PARAM}={self.media_key}"

    def listed_media_url(
        self,
        path: Path,
        *,
        volume: str | None,
        bank: Path | None = None,
        of_work: bool = True,
    ) -> str | None:
        """As ``media_url``, for an answer that lists hundreds of sounds at each poll: a file
        whose stamp has not changed keeps its address without being looked up again. ``bank``:
        the folder of the voice bank's sounds, for one of them; ``of_work`` False: shown for
        itself, not for a voice of the work, and no boundary hides it."""
        if of_work and spoilers.is_hidden(self.project, volume):
            return None
        stamp = filememo.stamp(path)
        key = (str(path), volume, of_work)
        with self._kept_lock:
            listed = self._listed.get(key)
        if listed is not None and listed[0] == stamp and self.files.still_listed(listed[1]):
            return f"/media/{listed[1]}?{MEDIA_KEY_PARAM}={self.media_key}"
        file_id = self.files.register(path, root=bank)
        self._grant(file_id, volume, not of_work)
        with self._kept_lock:
            self._listed[key] = (stamp, file_id)
        return f"/media/{file_id}?{MEDIA_KEY_PARAM}={self.media_key}"

    def kept_media_url(
        self,
        key: tuple[str, ...],
        path: str | Path,
        *,
        volume: str | None,
        blind: bool = False,
        anonymous: bool = False,
    ) -> str | None:
        """As ``media_url``, but the address of ``key`` is drawn once and kept for the
        server's life (a blind variant keeps its id from one poll to the next, instead of
        a new one each time). Drawn again only if the registry forgot it. None also for a
        file that cannot be listed (missing, not a sound, outside the work)."""
        if spoilers.is_hidden(self.project, volume) and not anonymous:
            return None
        resolved = Path(path).resolve()
        with self._kept_lock:
            file_id = self._kept.get(key)
            entry = self.files.lookup(file_id) if file_id else None
            if entry is None or entry.path != resolved:
                try:
                    file_id = self.files.register(resolved, blind=blind)
                except ValueError:
                    return None
                self._kept[key] = file_id
            self._grants.setdefault(file_id, set()).add((volume, anonymous))
        if not resolved.is_file():
            return None
        return f"/media/{file_id}?{MEDIA_KEY_PARAM}={self.media_key}"

    def allowed_hosts(self) -> set[str]:
        return {f"127.0.0.1:{self.port}", f"localhost:{self.port}"}

    def allowed_origins(self) -> set[str]:
        return {f"http://{host}" for host in self.allowed_hosts()}


def _finite_only(value: Any) -> Any:
    """``value`` with every number that is not finite as None: Python's JSON reader takes
    ``NaN`` and ``Infinity`` from a file under ``build/``, a browser's refuses them."""
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, dict):
        return {k: _finite_only(v) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [_finite_only(v) for v in value]
    return value


def _same_secret(given: str | None, expected: str) -> bool:
    if not given:
        return False
    return hmac.compare_digest(given.encode("utf-8", "replace"), expected.encode("utf-8"))


def report_internal(project: Project, error: BaseException) -> None:
    """An unexpected error, on the console: past a boundary, only its type and a path."""
    if project.read_up_to is None:
        traceback.print_exception(error, file=sys.stderr)
        return
    summary = f"fullcast ui: internal error {type(error).__name__}"
    try:
        full = "".join(traceback.format_exception(error))
        where = spoilers.write_private_at(project.root, None, {"traceback": full})
    except Exception:  # noqa: BLE001 - never show the message, whatever failed
        print(f"{summary} (could not write the details to build/private/)", file=sys.stderr)
        return
    print(f"{summary} (traceback: {where})", file=sys.stderr)


class _Handler(BaseHTTPRequestHandler):
    server_version = "fullcast"
    sys_version = ""
    timeout = 60
    server: _HTTPServer

    # -- plumbing --------------------------------------------------------------------------

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        pass  # addresses carry the media key: nothing is logged

    @property
    def app(self) -> App:
        return self.server.app

    def _start(self, status: int, content_type: str, length: int, extra: Iterable = ()) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(length))
        for name, value in (*SECURITY_HEADERS, *extra):
            self.send_header(name, value)
        self.end_headers()
        self._started = True

    def _send_json(self, status: int, body: Any, extra: Iterable = ()) -> None:
        data = json.dumps(_finite_only(body), ensure_ascii=False, allow_nan=False).encode()
        self._start(status, "application/json; charset=utf-8", len(data), extra)
        if self.command != "HEAD":
            self.wfile.write(data)

    def _send_error(self, error: ApiError) -> None:
        extra = [("Allow", ", ".join(error.allow))] if error.allow else []
        self._send_json(error.status, {"error": error.code}, extra)

    def send_error(self, code: int, message: str | None = None, explain: str | None = None) -> None:
        """The standard library's own errors (bad request line, unknown method), as JSON."""
        codes = {400: "bad_request", 404: "not_found", 408: "timeout", 414: "uri_too_long",
                 431: "headers_too_large", 501: "not_implemented", 505: "bad_version"}  # fmt: skip
        self.close_connection = True
        try:
            self._send_json(code, {"error": codes.get(code, "error")})
        except OSError:
            pass

    def do_GET(self) -> None:  # noqa: N802
        self._handle()

    do_HEAD = do_POST = do_PUT = do_PATCH = do_DELETE = do_OPTIONS = do_GET  # noqa: N815

    # -- one request -----------------------------------------------------------------------

    def _handle(self) -> None:
        self._started = False
        self.close_connection = True
        if self.request_version == "HTTP/0.9":
            return  # no headers to check, none to send: closed without a word
        try:
            self._refuse_unless_ours()
            if not self.path.startswith("/"):
                raise ApiError(400, "bad_request")
            url = urlsplit(self.path)
            path = url.path
            if path.startswith("/api/"):
                self._api(path, url.query)
            elif path.startswith("/media/"):
                self._media(path[len("/media/") :], url.query)
            elif path == "/" or path.startswith("/static/"):
                self._static(path)
            else:
                raise ApiError(404, "not_found")
        except ApiError as error:
            if not self._started:
                with contextlib.suppress(OSError):  # the client may have left
                    self._send_error(error)
        except (ConnectionError, TimeoutError):
            pass  # the page went away (a player that seeks drops its last request)
        except Exception as error:  # noqa: BLE001 - never a traceback in a response
            report_internal(self.app.project, error)
            if not self._started:
                with contextlib.suppress(OSError):
                    self._send_json(500, {"error": "internal"})

    def _refuse_unless_ours(self) -> None:
        hosts = self.headers.get_all("Host") or []
        if len(hosts) != 1 or hosts[0].strip().lower() not in self.app.allowed_hosts():
            raise ApiError(403, "forbidden_host")
        origins = self.headers.get_all("Origin") or []
        if any(origin.strip().lower() not in self.app.allowed_origins() for origin in origins):
            raise ApiError(403, "forbidden_origin")
        if (self.headers.get("Sec-Fetch-Site") or "").strip().lower() == "cross-site":
            raise ApiError(403, "forbidden_origin")

    def _only(self, *methods: str) -> None:
        if self.command not in methods:
            raise ApiError(405, "method_not_allowed", allow=methods)

    # -- the page's files ------------------------------------------------------------------

    def _static(self, path: str) -> None:
        self._only("GET", "HEAD")
        name = "index.html" if path == "/" else path[len("/static/") :]
        if name != "index.html" and not _STATIC_NAME.fullmatch(name):
            raise ApiError(404, "not_found")
        data = self.app.static.get(name)
        if data is None:
            raise ApiError(404, "not_found")
        self._start(200, STATIC_TYPES[Path(name).suffix], len(data))
        if self.command != "HEAD":
            self.wfile.write(data)

    # -- the API ---------------------------------------------------------------------------

    def _api(self, path: str, query: str) -> None:
        if not _same_secret(self.headers.get(TOKEN_HEADER), self.app.token):
            raise ApiError(401, "unauthorized")
        handler, params = self.app.router.match(self.command, path)
        body = self._read_body() if self.command in ("POST", "PUT", "PATCH") else None
        values = {key: items[-1] for key, items in parse_qs(query, keep_blank_values=True).items()}
        request = Request(self.app, self.command, path, params, values, body)
        # an answer that writes nothing speaks of one state of each file; a request that writes
        # looks at the files again after it
        self.app.looked_at = params.get("volume", self.app.looked_at)
        once = self.command in ("GET", "HEAD")
        with self.app.busy(), filememo.keeping(once=once):
            result = handler(request)
        if isinstance(result, Reply):
            self._send_json(result.status, result.body)
        else:
            self._send_json(200, result)

    def _read_body(self) -> Any:
        kind = (self.headers.get("Content-Type") or "").split(";")[0].strip().lower()
        if kind != "application/json":
            raise ApiError(415, "json_expected")
        length = self.headers.get("Content-Length")
        if length is None or not length.isascii() or not length.isdigit():
            raise ApiError(411, "length_required")
        if int(length) > MAX_BODY:
            raise ApiError(413, "body_too_large")
        raw = self.rfile.read(int(length))
        try:
            return json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            raise ApiError(400, "bad_json") from None

    # -- the sounds ------------------------------------------------------------------------

    def _media(self, file_id: str, query: str) -> None:
        self._only("GET", "HEAD")
        keys = parse_qs(query).get(MEDIA_KEY_PARAM, [])
        if len(keys) != 1 or not _same_secret(keys[0], self.app.media_key):
            raise ApiError(401, "unauthorized")
        entry = self.app.files.lookup(file_id)
        if entry is None:  # unknown, or the file changed since its address was given
            raise ApiError(404, "not_found")
        if not self.app.may_serve(file_id):  # its volume is now past the boundary
            raise ApiError(404, "not_found")
        extra = [("Accept-Ranges", "bytes")]
        header = self.headers.get("Range")
        if media.parse_range_shape(header):
            # a part: read whole (at most MAX_PART bytes) and the file closed before sending,
            # so that lot 1 can replace it meanwhile (files.py); the browser asks for the rest
            try:
                start, end, size, data = media.read_window(
                    entry, header, read=self.command != "HEAD"
                )
            except RangeNotSatisfiable:
                raise ApiError(416, "range_not_satisfiable") from None
            except OSError:
                raise ApiError(404, "not_found") from None
            extra.append(("Content-Range", f"bytes {start}-{end}/{size}"))
            self._start(206, entry.content_type, end - start + 1, extra)
            if self.command != "HEAD":
                self.wfile.write(data)
            return
        # the whole file (no Range, or one that is not understood: HTTP lets it be sent), in
        # pieces each read through a short open (files.py): the first is read before the
        # headers, so that a file replaced since its id was given gets a 404
        if self.command == "HEAD":
            try:
                media.read_window(entry, None, read=False)
            except OSError:
                raise ApiError(404, "not_found") from None
            self._start(200, entry.content_type, entry.size, extra)
            return
        pieces = media.iter_pieces(entry)
        try:
            first = next(pieces, b"")
        except OSError:
            raise ApiError(404, "not_found") from None
        self._start(200, entry.content_type, entry.size, extra)
        self.wfile.write(first)
        try:
            for data in pieces:
                self.wfile.write(data)
        except OSError:
            # the file changed (or went) after the headers: the length promised cannot be
            # kept, so the connection ends early and the client sees a cut answer
            self.close_connection = True


class _HTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    # the page asks for all its files at once: past the queue (5 by default) Windows refuses
    # the connection, and a page that misses one module stays blank
    request_queue_size = 128
    allow_reuse_address = False  # on Windows it would let two servers share the port
    allow_reuse_port = False
    app: App

    def handle_error(self, request: Any, client_address: Any) -> None:
        """What escaped a request (``socketserver`` would print its traceback): nothing for a
        client that left, and the boundary's rule for anything else."""
        error = sys.exc_info()[1]
        if error is None or isinstance(error, ConnectionError | TimeoutError):
            return
        report_internal(self.app.project, error)

    def server_bind(self) -> None:
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        # not HTTPServer.server_bind: its name lookup (getfqdn) can take seconds
        socketserver.TCPServer.server_bind(self)
        self.server_name = HOST
        self.server_port = self.server_address[1]


class Server:
    """A running page server. ``start()`` serves from a thread (tests), ``serve_forever()``
    from the caller's (the command); ``stop()`` ends both."""

    def __init__(self, httpd: _HTTPServer, app: App) -> None:
        self._httpd = httpd
        self.app = app
        self._thread: threading.Thread | None = None
        self._warming: threading.Event | None = None
        self._indexed: Path | None = None  # the work whose index is open

    @property
    def port(self) -> int:
        return self.app.port

    @property
    def token(self) -> str:
        return self.app.token

    @property
    def files(self) -> FileRegistry:
        return self.app.files

    @property
    def base_url(self) -> str:
        return f"http://{HOST}:{self.port}"

    @property
    def url(self) -> str:
        """The address to open: the token in the fragment, never sent over the wire."""
        return f"{self.base_url}/#token={self.token}"

    def warm(self) -> None:
        """Open the index of the work (``pageindex``: this server alone does, until ``stop``)
        and make the slow first answers ready while the page asks for nothing (``warmup``)."""
        from fullcast.pageindex import Index
        from fullcast.ui import warmup

        self._indexed = self.app.project.root
        filememo.attach(self._indexed, Index(self._indexed, lambda: self.app.answering))
        self._warming = warmup.start(self.app)

    def serve_forever(self) -> None:
        self._httpd.serve_forever(poll_interval=0.05)

    def start(self) -> Server:
        self._thread = threading.Thread(target=self.serve_forever, daemon=True)
        self._thread.start()
        return self

    def stop(self) -> None:
        if self._warming is not None:
            self._warming.set()
        if self._thread is not None:
            self._httpd.shutdown()
            self._thread.join(timeout=5)
            self._thread = None
        self._httpd.server_close()
        if self._indexed is not None:
            filememo.detach(self._indexed)
            self._indexed = None

    def __enter__(self) -> Server:
        return self.start()

    def __exit__(self, *exc: object) -> None:
        self.stop()


def make_server(
    project: Project, port: int = 0, token: str | None = None, *, router: Router | None = None
) -> Server:
    """A server for ``project`` on ``127.0.0.1:port`` (0: a free port), not yet serving."""
    if router is None:
        load_routes()
        router = ROUTER
    app = App(project, router, token or secrets.token_urlsafe(32))
    try:
        httpd = _HTTPServer((HOST, port), _Handler)
    except OSError as error:
        code = getattr(error, "winerror", None) or error.errno
        if code in _ADDRESS_IN_USE:
            raise UiError(
                "port {port} is already in use on 127.0.0.1: choose another with --port, or "
                "leave --port out to take a free one",
                port=port,
            ) from None
        if code in _ACCESS_DENIED:
            raise UiError(
                "port {port} cannot be used (reserved by the system or not allowed): choose "
                "another with --port, or leave --port out to take a free one",
                port=port,
            ) from None
        raise
    httpd.app = app
    app.port = httpd.server_address[1]
    return Server(httpd, app)
