"""The page's server: who may call, what it serves, how routes answer, and ``fullcast ui``."""

import http.client
import json
import socket
import urllib.request

import pytest
from ui_client import TOKEN, call, post_json

from fullcast import cli
from fullcast.ui import command
from fullcast.ui import server as server_module
from fullcast.ui.routing import ApiError, Reply, Router
from fullcast.ui.server import CSP, UiError, make_server

# -- the page and its headers ---------------------------------------------------------------


def test_the_page_loads_with_its_module_and_style(server):
    page = call(server, "/", token=None)
    assert page.status == 200
    assert page.header("Content-Type") == "text/html; charset=utf-8"
    assert b'<script type="module" src="/static/app.js"></script>' in page.body
    script = call(server, "/static/app.js", token=None)
    assert script.status == 200
    assert script.header("Content-Type") == "text/javascript; charset=utf-8"
    style = call(server, "/static/style.css", token=None)
    assert style.header("Content-Type") == "text/css; charset=utf-8"
    sign = call(server, "/static/icon.svg", token=None)
    assert sign.header("Content-Type").startswith("image/svg+xml")


def test_the_server_can_be_queried_with_urllib(server):
    request = urllib.request.Request(
        f"{server.base_url}/api/overview", headers={"X-Fullcast-Token": TOKEN}
    )
    with urllib.request.urlopen(request, timeout=10) as response:
        assert json.load(response)["project"]["title"] == "Test Work"


@pytest.mark.parametrize("path", ["/", "/static/app.js", "/api/overview", "/api/nothing", "/x"])
def test_every_response_carries_the_security_headers(server, path):
    answer = call(server, path)
    assert answer.header("Cache-Control") == "no-store"
    assert answer.header("X-Content-Type-Options") == "nosniff"
    assert answer.header("Content-Security-Policy") == CSP
    assert answer.header("Referrer-Policy") == "no-referrer"


def test_the_policy_allows_only_the_servers_own_resources():
    rules = dict(rule.strip().split(" ", 1) for rule in CSP.split(";"))
    assert rules["default-src"] == "'none'"
    for name in ("script-src", "style-src", "media-src", "connect-src"):
        assert rules[name] == "'self'", name
    assert "unsafe" not in CSP and "http" not in CSP and "*" not in CSP


@pytest.mark.parametrize(
    "path", ["/static/../server.py", "/static/missing.js", "/static/APP.JS", "/index.html",
             "/static/", "/static/app.js/x"],
)  # fmt: skip
def test_only_the_pages_own_files_are_served(server, path):
    answer = call(server, path, token=None)
    assert answer.status == 404
    assert answer.json() == {"error": "not_found"}


# -- the token, the host, the origin --------------------------------------------------------


def test_an_api_call_without_the_token_is_refused(server):
    answer = call(server, "/api/overview", token=None)
    assert answer.status == 401
    assert answer.json() == {"error": "unauthorized"}


@pytest.mark.parametrize("token", ["", "wrong", TOKEN[:-1], TOKEN + "x", TOKEN.upper(), "é"])
def test_an_api_call_with_a_wrong_token_is_refused(server, token):
    answer = call(server, "/api/overview", token=token)
    assert answer.status == 401
    assert answer.json() == {"error": "unauthorized"}


def test_the_token_is_checked_before_the_route_is_looked_up(server):
    assert call(server, "/api/nothing", token=None).status == 401
    assert call(server, "/api/nothing").status == 404


def test_the_right_token_is_accepted(server):
    assert call(server, "/api/overview").status == 200


def test_a_token_is_drawn_for_each_run(project):
    first = make_server(project)
    second = make_server(project)
    try:
        assert first.token != second.token
        assert len(first.token) >= 40
        assert first.url == f"http://127.0.0.1:{first.port}/#token={first.token}"
    finally:
        first.stop()
        second.stop()


@pytest.mark.parametrize(
    "host",
    ["evil.example", "evil.example:{port}", "127.0.0.1", "127.0.0.1:1", "localhost",
     "127.0.0.2:{port}", "[::1]:{port}", "0.0.0.0:{port}", "127.0.0.1:{port}.evil.example", None],
)  # fmt: skip
def test_a_foreign_host_is_refused(server, host):
    if host is not None:
        host = host.format(port=server.port)
    for path in ("/", "/api/overview"):
        answer = call(server, path, host=host)
        assert answer.status == 403
        assert answer.json() == {"error": "forbidden_host"}


@pytest.mark.parametrize("host", ["127.0.0.1:{port}", "localhost:{port}", "LOCALHOST:{port}"])
def test_the_servers_own_names_are_accepted(server, host):
    assert call(server, "/api/overview", host=host.format(port=server.port)).status == 200


@pytest.mark.parametrize(
    "origin",
    ["http://evil.example", "null", "http://127.0.0.1", "https://127.0.0.1:{port}",
     "http://127.0.0.1:1", "http://localhost:{port}.evil.example", ""],
)  # fmt: skip
def test_a_foreign_origin_is_refused(server, origin):
    origin = origin.format(port=server.port)
    answer = call(server, "/api/overview", headers={"Origin": origin})
    assert answer.status == 403
    assert answer.json() == {"error": "forbidden_origin"}
    posted = post_json(server, "/api/overview", {}, headers={"Origin": origin})
    assert posted.status == 403


@pytest.mark.parametrize("origin", ["http://127.0.0.1:{port}", "http://localhost:{port}"])
def test_the_servers_own_origin_is_accepted(server, origin):
    answer = call(server, "/api/overview", headers={"Origin": origin.format(port=server.port)})
    assert answer.status == 200


def test_a_cross_site_fetch_is_refused_even_without_an_origin(server):
    answer = call(server, "/", headers={"Sec-Fetch-Site": "cross-site"})
    assert answer.status == 403
    assert call(server, "/", headers={"Sec-Fetch-Site": "same-origin"}).status == 200


# -- routes ---------------------------------------------------------------------------------


@pytest.fixture
def routed(project):
    """A server on a router of its own, with a route of each kind."""
    router = Router()

    @router.route("GET", "/api/things/<thing>/parts/<part>")
    def get_part(request):
        return {"thing": request.params["thing"], "part": request.params["part"],
                "query": request.query}  # fmt: skip

    @router.route("POST", "/api/things/<thing>")
    def post_thing(request):
        return Reply(201, {"got": request.body, "thing": request.params["thing"]})

    @router.route("GET", "/api/refused")
    def refused(request):
        raise ApiError(409, "already_running")

    @router.route("GET", "/api/broken")
    def broken(request):
        raise RuntimeError(f"failed while reading {request.project.root}")

    running = make_server(project, token=TOKEN, router=router).start()
    try:
        yield running
    finally:
        running.stop()


def test_a_route_gets_its_parameters_and_query(routed):
    answer = call(routed, "/api/things/vol03/parts/ch-01.2?since=4&x=&since=7")
    assert answer.status == 200
    assert answer.json() == {"thing": "vol03", "part": "ch-01.2", "query": {"since": "7", "x": ""}}


def test_a_post_gets_its_json_body_and_can_answer_another_status(routed):
    answer = post_json(routed, "/api/things/a", {"note": "fine"})
    assert answer.status == 201
    assert answer.json() == {"got": {"note": "fine"}, "thing": "a"}


@pytest.mark.parametrize(
    "path", ["/api/things/../parts/x", "/api/things/..%2F..%2Fproject.toml/parts/x",
             "/api/things/a%5Cb/parts/x", "/api/things/./parts/x", "/api/things//parts/x",
             "/api/things/a/parts/x/y"],
)  # fmt: skip
def test_a_parameter_is_never_a_path(routed, path):
    answer = call(routed, path)
    assert answer.status == 404
    assert answer.json() == {"error": "not_found"}


def test_an_unknown_route_and_a_wrong_method_answer_in_json(routed):
    missing = call(routed, "/api/nothing")
    assert (missing.status, missing.json()) == (404, {"error": "not_found"})
    wrong = call(routed, "/api/refused", "POST", body=b"{}",
                 headers={"Content-Type": "application/json"})  # fmt: skip
    assert (wrong.status, wrong.json()) == (405, {"error": "method_not_allowed"})
    assert wrong.header("Allow") == "GET"
    for method in ("PUT", "DELETE", "PATCH", "OPTIONS"):
        assert call(routed, "/api/refused", method).status == 405, method
    odd = call(routed, "/api/refused", "BREW")
    assert odd.status == 501
    assert odd.json() == {"error": "not_implemented"}


def test_a_head_on_a_route_sends_the_headers_only(routed):
    answer = call(routed, "/api/things/a/parts/b", "HEAD")
    assert answer.status == 200
    assert answer.body == b""
    assert int(answer.header("Content-Length")) > 0


def test_a_refusal_is_a_fixed_code(routed):
    answer = call(routed, "/api/refused")
    assert (answer.status, answer.json()) == (409, {"error": "already_running"})


def test_an_unexpected_error_shows_no_traceback_and_no_path(routed, project, capsys):
    answer = call(routed, "/api/broken")
    assert answer.status == 500
    assert answer.json() == {"error": "internal"}
    assert b"Traceback" not in answer.body and b"RuntimeError" not in answer.body
    assert str(project.root).encode() not in answer.body
    # past a boundary, the console gets the type and where the traceback went, not the text
    err = capsys.readouterr().err
    assert "RuntimeError" in err and "build/private/" in err
    assert str(project.root) not in err


@pytest.mark.parametrize(
    "headers, body, status, code",
    [
        ({"Content-Type": "text/plain"}, b"{}", 415, "json_expected"),
        ({}, b"{}", 415, "json_expected"),
        ({"Content-Type": "application/json"}, b"{not json", 400, "bad_json"),
        ({"Content-Type": "application/json"}, b"\xff\xfe", 400, "bad_json"),
    ],
)
def test_a_body_must_be_json(routed, headers, body, status, code):
    answer = call(routed, "/api/things/a", "POST", headers=headers, body=body)
    assert (answer.status, answer.json()) == (status, {"error": code})


def test_a_body_too_large_is_refused_unread(routed):
    answer = call(routed, "/api/things/a", "POST", headers={
        "Content-Type": "application/json",
        "Content-Length": str(server_module.MAX_BODY + 1)})  # fmt: skip
    assert (answer.status, answer.json()) == (413, {"error": "body_too_large"})


def test_a_route_must_be_an_api_path_with_plain_segments():
    router = Router()
    for pattern in ("/media/<x>", "/api/a b", "/api/<x>/<x>", "/api/../x", "/api/A"):
        with pytest.raises(ValueError):
            router.route("GET", pattern)
    with pytest.raises(ValueError):
        router.route("HEAD", "/api/x")
    with pytest.raises(ValueError):
        ApiError(400, "Not a code")


def test_a_route_cannot_be_registered_twice():
    router = Router()
    router.route("GET", "/api/x")(lambda request: 1)
    with pytest.raises(ValueError, match="already"):
        router.route("GET", "/api/x")(lambda request: 2)


# -- sounds ---------------------------------------------------------------------------------


def write_sound(project, name="vol01/ch01/take.wav", size=1000):
    path = project.root / "build" / "takes" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    data = bytes(i % 251 for i in range(size))
    path.write_bytes(data)
    return path, data


def test_a_listed_sound_is_served_whole(server, project):
    path, data = write_sound(project)
    url = server.app.media_url(path, volume="vol01")
    answer = call(server, url, token=None)
    assert answer.status == 200
    assert answer.body == data
    assert answer.header("Content-Type") == "audio/wav"
    assert answer.header("Content-Length") == str(len(data))
    assert answer.header("Accept-Ranges") == "bytes"


@pytest.mark.parametrize(
    "header, start, end",
    [("bytes=0-9", 0, 9), ("bytes=990-", 990, 999), ("bytes=-5", 995, 999),
     ("bytes=100-199", 100, 199), ("bytes=900-5000", 900, 999)],
)  # fmt: skip
def test_a_sound_is_served_in_part_for_the_player_to_seek(server, project, header, start, end):
    path, data = write_sound(project)
    url = server.app.media_url(path, volume="vol01")
    answer = call(server, url, token=None, headers={"Range": header})
    assert answer.status == 206
    assert answer.body == data[start : end + 1]
    assert answer.header("Content-Range") == f"bytes {start}-{end}/1000"
    assert answer.header("Content-Length") == str(end - start + 1)


def test_a_range_past_the_end_is_refused(server, project):
    path, _ = write_sound(project)
    url = server.app.media_url(path, volume="vol01")
    answer = call(server, url, token=None, headers={"Range": "bytes=1000-"})
    assert (answer.status, answer.json()) == (416, {"error": "range_not_satisfiable"})


def test_a_head_on_a_sound_sends_its_headers_only(server, project):
    path, _ = write_sound(project)
    answer = call(server, server.app.media_url(path, volume="vol01"), "HEAD", token=None)
    assert answer.status == 200
    assert answer.body == b""
    assert answer.header("Content-Length") == "1000"


@pytest.mark.parametrize(
    "name, kind",
    [("a.flac", "audio/flac"), ("a.mp3", "audio/mpeg"), ("a.m4a", "audio/mp4")],
)
def test_each_sound_format_has_its_type(server, project, name, kind):
    path, _ = write_sound(project, f"vol01/{name}")
    answer = call(server, server.app.media_url(path, volume="vol01"), token=None)
    assert answer.header("Content-Type") == kind


def test_a_sound_says_nothing_of_its_source(server, project):
    path, _ = write_sound(project, "vol01/ch07/seed-42-variant-b.wav")
    answer = call(server, server.app.media_url(path, volume="vol01"), token=None,
                  headers={"Range": "bytes=0-9"})  # fmt: skip
    names = {name.lower() for name in answer.headers.keys()}
    for name in ("last-modified", "etag", "content-disposition", "content-location", "link"):
        assert name not in names
    text = str(answer.headers)
    for word in ("seed", "variant", "ch07", "take", ".wav", "build"):
        assert word not in text, word


def test_a_sound_without_its_media_key_is_refused(server, project):
    path, _ = write_sound(project)
    url = server.app.media_url(path, volume="vol01")
    bare = url.split("?")[0]
    assert call(server, bare, token=None).status == 401
    assert call(server, bare).status == 401  # the API's header does not open a sound
    assert call(server, f"{bare}?k=wrong", token=None).status == 401
    assert call(server, f"{bare}?k={TOKEN}", token=None).status == 401  # the token is not it
    twice = f"{url}&k={server.app.media_key}"
    assert call(server, twice, token=None).status == 401
    answer = call(server, bare, token=None)
    assert answer.json() == {"error": "unauthorized"}


def test_the_media_key_is_not_the_token(server):
    assert server.app.media_key != server.token
    assert server.token not in server.app.media_key


@pytest.mark.parametrize(
    "file_id",
    ["..%2F..%2Fproject.toml", "../project.toml", "..", "project.toml", "C:%5Cwork%5Ca.wav",
     "%2Fetc%2Fpasswd", "build/takes/vol01/ch01/take.wav"],
)  # fmt: skip
def test_a_path_like_media_id_is_refused(server, project, file_id):
    write_sound(project)
    answer = call(server, f"/media/{file_id}?k={server.app.media_key}", token=None)
    assert answer.status == 404
    assert answer.json() == {"error": "not_found"}


def test_a_file_outside_the_registry_is_refused(server, project):
    path, _ = write_sound(project)
    server.app.media_url(path, volume="vol01")
    unknown = "Q" * 32
    answer = call(server, f"/media/{unknown}?k={server.app.media_key}", token=None)
    assert (answer.status, answer.json()) == (404, {"error": "not_found"})


def test_a_file_outside_the_work_cannot_be_listed(server, tmp_path):
    outside = tmp_path / "elsewhere" / "a.wav"
    outside.parent.mkdir()
    outside.write_bytes(b"RIFF")
    with pytest.raises(ValueError):
        server.app.media_url(outside, volume="vol01")


def test_a_sound_removed_after_listing_is_not_found(server, project):
    path, _ = write_sound(project)
    url = server.app.media_url(path, volume="vol01")
    path.unlink()
    assert call(server, url, token=None).status == 404


def test_a_sound_is_only_served_by_get_and_head(server, project):
    path, _ = write_sound(project)
    url = server.app.media_url(path, volume="vol01")
    answer = call(server, url, "POST", token=None, body=b"{}",
                  headers={"Content-Type": "application/json"})  # fmt: skip
    assert answer.status == 405


def test_no_sound_of_a_restricted_volume_gets_an_address(server, project):
    path, _ = write_sound(project, "vol03/ch01/take.wav")
    assert server.app.media_url(path, volume="vol03") is None
    assert server.app.media_url(path, volume=None) is None  # boundary set: fail closed
    assert server.app.media_url(path, volume="vol03", anonymous=True) is not None
    assert server.app.media_url(path, volume="vol02") is not None


def test_a_blind_sound_has_an_address_of_its_own(server, project):
    path, _ = write_sound(project)
    shown = server.app.media_url(path, volume="vol01")
    blind = server.app.media_url(path, volume="vol01", blind=True)
    assert shown != blind
    assert call(server, blind, token=None).status == 200


# -- start and stop -------------------------------------------------------------------------


def test_the_server_listens_on_the_loopback_only(server):
    assert server._httpd.server_address[0] == "127.0.0.1"


def test_a_port_already_taken_gives_a_clear_message(project):
    taken = socket.socket()
    taken.bind(("127.0.0.1", 0))
    taken.listen()
    port = taken.getsockname()[1]
    try:
        with pytest.raises(UiError, match=f"port {port} is already in use"):
            make_server(project, port=port)
    finally:
        taken.close()


def test_stop_closes_the_port(project):
    running = make_server(project, token=TOKEN).start()
    port = running.port
    assert call(running, "/", token=None).status == 200
    running.stop()
    with pytest.raises(OSError):
        socket.create_connection(("127.0.0.1", port), timeout=1).close()


# -- fullcast ui ----------------------------------------------------------------------------


@pytest.fixture
def no_serving(monkeypatch):
    """``serve_forever`` returns as if the user pressed Ctrl+C at once."""
    seen = {}

    def interrupted(self):
        seen["port"] = self.port
        probe = socket.socket()
        try:  # the port is bound while the command "serves"
            assert probe.connect_ex(("127.0.0.1", self.port)) == 0
        finally:
            probe.close()
        raise KeyboardInterrupt

    monkeypatch.setattr(server_module.Server, "serve_forever", interrupted)
    opened = []
    monkeypatch.setattr(command.webbrowser, "open", opened.append)
    return seen, opened


def test_fullcast_ui_prints_the_address_and_stops_on_ctrl_c(project, no_serving, capsys):
    seen, opened = no_serving
    code = cli.main(["ui", "--no-open", "--project", str(project.root)])
    out = capsys.readouterr().out
    assert code == 0
    assert f"http://127.0.0.1:{seen['port']}/#token=" in out
    assert "Ctrl+C" in out and "Stopped." in out
    assert opened == []


def test_fullcast_ui_opens_the_browser_unless_told_not_to(project, no_serving, capsys):
    seen, opened = no_serving
    assert cli.main(["ui", "--project", str(project.root)]) == 0
    assert len(opened) == 1
    assert opened[0].startswith(f"http://127.0.0.1:{seen['port']}/#token=")
    assert opened[0] in capsys.readouterr().out


def test_fullcast_ui_on_a_port_already_taken_says_so(project, no_serving, capsys):
    taken = socket.socket()
    taken.bind(("127.0.0.1", 0))
    taken.listen()
    port = taken.getsockname()[1]
    try:
        code = cli.main(["ui", "--no-open", "--port", str(port), "--project", str(project.root)])
    finally:
        taken.close()
    assert code == 1
    assert f"port {port} is already in use" in capsys.readouterr().err


@pytest.mark.parametrize("port", ["-1", "65536", "http"])
def test_fullcast_ui_refuses_a_port_that_is_not_one(project, port, capsys):
    with pytest.raises(SystemExit):
        cli.main(["ui", "--no-open", "--port", port, "--project", str(project.root)])
    assert "a port is a number from 0 to 65535" in capsys.readouterr().err


# -- clients that leave, old or odd requests --------------------------------------------------


def test_an_error_sent_to_a_client_that_left_prints_nothing(server, monkeypatch, capsys):
    def gone(self, error):
        raise ConnectionResetError(10054, "the client went away")

    monkeypatch.setattr(server_module._Handler, "_send_error", gone)
    with pytest.raises(http.client.RemoteDisconnected):
        call(server, "/api/overview", token=None)
    monkeypatch.undo()
    assert call(server, "/api/overview").status == 200  # still serving
    captured = capsys.readouterr()
    assert "Traceback" not in captured.err and "ConnectionResetError" not in captured.err


def test_the_server_never_prints_a_traceback_for_a_departed_client(server, capsys):
    for error in (ConnectionResetError, ConnectionAbortedError, BrokenPipeError, TimeoutError):
        try:
            raise error("gone")
        except OSError:
            server._httpd.handle_error(None, ("127.0.0.1", 1))
    assert capsys.readouterr().err == ""


def test_any_other_error_escaping_a_request_shows_no_text_past_the_boundary(server, capsys):
    try:
        raise RuntimeError("The hero opens the sealed door")
    except RuntimeError:
        server._httpd.handle_error(None, ("127.0.0.1", 1))
    err = capsys.readouterr().err
    assert "sealed door" not in err and "Traceback" not in err
    assert "RuntimeError" in err and "build/private/" in err


def test_an_http_0_9_request_is_refused_without_a_private_file(server, project, capsys):
    with socket.create_connection(("127.0.0.1", server.port), timeout=5) as raw:
        raw.sendall(b"GET /\r\n")
        raw.shutdown(socket.SHUT_WR)
        received = b""
        while chunk := raw.recv(4096):
            received += chunk
    assert b"<!doctype" not in received
    assert not project.private_dir.exists() or not any(project.private_dir.iterdir())
    assert "Traceback" not in capsys.readouterr().err
    assert call(server, "/", token=None).status == 200


def test_a_range_with_thousands_of_digits_is_ignored(server, project):
    path, data = write_sound(project)
    url = server.app.media_url(path, volume="vol01")
    for header in ("bytes=" + "9" * 5000 + "-", "bytes=0-" + "9" * 5000, "bytes=-" + "9" * 5000):
        answer = call(server, url, token=None, headers={"Range": header})
        assert (answer.status, answer.body) == (200, data), header[:12]
    assert not project.private_dir.exists() or not any(project.private_dir.iterdir())


def test_a_sound_rewritten_is_served_at_a_new_address_only(server, project):
    path, data = write_sound(project)
    old_url = server.app.media_url(path, volume="vol01")
    assert call(server, old_url, token=None).body == data
    path.write_bytes(b"N" * 1500)
    gone = call(server, old_url, token=None, headers={"Range": "bytes=0-9"})
    assert (gone.status, gone.json()) == (404, {"error": "not_found"})  # never the new bytes
    new_url = server.app.media_url(path, volume="vol01")
    assert new_url != old_url
    assert call(server, new_url, token=None).body == b"N" * 1500
    key = ("test", "kept")
    kept = server.app.kept_media_url(key, path, volume="vol01")
    path.write_bytes(b"M" * 1600)
    assert server.app.kept_media_url(key, path, volume="vol01") != kept


def test_a_part_asked_to_the_end_is_answered_in_pieces(server, project, monkeypatch):
    from fullcast.ui import files

    monkeypatch.setattr(files, "MAX_PART", 100)
    path, data = write_sound(project)
    url = server.app.media_url(path, volume="vol01")
    answer = call(server, url, token=None, headers={"Range": "bytes=50-"})
    assert answer.status == 206 and answer.body == data[50:150]
    assert answer.header("Content-Range") == "bytes 50-149/1000"
    assert call(server, url, token=None).body == data  # no Range: the whole file


def test_a_whole_sound_is_sent_in_pieces_each_read_with_the_file_closed(server, project,
                                                                      monkeypatch):  # fmt: skip
    """Without Range (or with one the server does not take), the whole file is sent, read in
    bounded pieces through short opens: never held open while a slow client reads, never
    whole in memory."""
    from fullcast.ui import files

    monkeypatch.setattr(files, "MAX_PART", 100)
    opened = []
    original = files._open_checked
    monkeypatch.setattr(files, "_open_checked", lambda *a: opened.append(1) or original(*a))
    path, data = write_sound(project)
    url = server.app.media_url(path, volume="vol01")
    for headers in ({}, {"Range": "bytes=0-1,5-9"}):
        opened.clear()
        answer = call(server, url, token=None, headers=headers)
        assert answer.status == 200 and answer.body == data
        assert answer.header("Content-Length") == "1000"
        assert len(opened) == 10  # one short open per piece


def test_a_head_with_a_range_reads_nothing(server, project, monkeypatch):
    from fullcast.ui import files

    reads = []
    original = files._read_at
    monkeypatch.setattr(files, "_read_at", lambda *a: reads.append(1) or original(*a))
    path, _ = write_sound(project)
    url = server.app.media_url(path, volume="vol01")
    answer = call(server, url, "HEAD", token=None, headers={"Range": "bytes=10-"})
    assert answer.status == 206 and answer.body == b""
    assert answer.header("Content-Range") == "bytes 10-999/1000"
    assert answer.header("Content-Length") == "990"
    assert call(server, url, "HEAD", token=None).header("Content-Length") == "1000"
    assert reads == []


# -- the boundary as the project file says it now (C/I-3) ------------------------------------


def set_boundary(project, line):
    """Rewrite ``read_up_to`` in project.toml, as the owner does while the page is open."""
    config = project.config_path
    kept = [x for x in config.read_text(encoding="utf-8").splitlines()
            if not x.startswith("read_up_to")]  # fmt: skip
    at = kept.index("[project]") + 1
    if line:
        kept.insert(at, line)
    config.write_text("\n".join(kept) + "\n", encoding="utf-8")


def overview_of(server):
    answer = call(server, "/api/overview")
    assert answer.status == 200, answer.body
    return answer.json()


def test_a_boundary_lowered_while_the_page_is_open_applies_to_the_next_answer(server, project):
    for volume in ("vol01", "vol02"):
        (project.text_dir / volume).mkdir(parents=True)
    path, data = write_sound(project, "vol02/ch01/take.wav")
    url = server.app.media_url(path, volume="vol02")
    assert call(server, url, token=None).body == data
    assert {v["volume"]: v["restricted"] for v in overview_of(server)["volumes"]} == {
        "vol01": False, "vol02": False}  # fmt: skip
    set_boundary(project, 'read_up_to = "vol01"')
    assert {v["volume"]: v["restricted"] for v in overview_of(server)["volumes"]} == {
        "vol01": False, "vol02": True}  # fmt: skip
    # the address given while vol02 was read no longer plays, and no new one is given
    assert call(server, url, token=None).status == 404
    assert server.app.media_url(path, volume="vol02") is None
    set_boundary(project, 'read_up_to = "vol02"')  # raised again: open again
    assert call(server, url, token=None).body == data


def test_a_boundary_set_where_there_was_none_applies_at_once(server, project):
    set_boundary(project, None)
    (project.text_dir / "vol03").mkdir(parents=True)
    path, _ = write_sound(project, "vol03/ch01/take.wav")
    url = server.app.media_url(path, volume="vol03")
    assert url is not None and call(server, url, token=None).status == 200
    set_boundary(project, 'read_up_to = "vol02"')
    assert overview_of(server)["volumes"][0]["restricted"] is True
    assert call(server, url, token=None).status == 404


@pytest.mark.parametrize("text", ["[project\nnot toml", None])
def test_a_project_file_that_cannot_be_read_restricts_every_volume(server, project, text):
    (project.text_dir / "vol01").mkdir(parents=True)
    path, _ = write_sound(project)
    url = server.app.media_url(path, volume="vol01")
    original = project.config_path.read_text(encoding="utf-8")
    if text is None:
        project.config_path.unlink()
    else:
        project.config_path.write_text(text, encoding="utf-8")
    overview = overview_of(server)
    assert overview["volumes"][0]["restricted"] is True
    # C N-2: the page says why (the file's name only), and recovers by itself
    assert overview["project"]["unreadable"] is True
    assert call(server, url, token=None).status == 404
    assert server.app.media_url(path, volume="vol01") is None
    project.config_path.write_text(original + "\n", encoding="utf-8")
    assert overview_of(server)["project"]["unreadable"] is False


def test_a_page_that_asks_all_its_files_at_once_is_never_refused_a_connection(project):
    waiting = []  # nothing accepts yet: each connection waits in the queue of the socket
    server = make_server(project)
    try:
        for _ in range(2 * len(server_module.static_files())):
            waiting.append(socket.create_connection(("127.0.0.1", server.port), timeout=5))
    finally:
        for connection in waiting:
            connection.close()
        server.stop()
