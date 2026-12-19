"""A client for the page's server that sends exactly what it is told (Host included)."""

from __future__ import annotations

import http.client
import json
from dataclasses import dataclass
from typing import Any

from fullcast.ui.server import TOKEN_HEADER

TOKEN = "test-token-0123456789abcdefghijklmnop"


@dataclass
class Answer:
    status: int
    headers: http.client.HTTPMessage
    body: bytes

    def json(self) -> Any:
        return json.loads(self.body.decode("utf-8"))

    def header(self, name: str) -> str | None:
        return self.headers.get(name)


def call(
    server: Any,
    path: str,
    method: str = "GET",
    *,
    token: str | None = TOKEN,
    host: str | None = "default",
    headers: dict[str, str] | None = None,
    body: bytes | None = None,
) -> Answer:
    """One request. ``host="default"``: ``127.0.0.1:<port>``; None: no Host header."""
    connection = http.client.HTTPConnection("127.0.0.1", server.port, timeout=10)
    try:
        connection.putrequest(method, path, skip_host=True, skip_accept_encoding=True)
        if host == "default":
            host = f"127.0.0.1:{server.port}"
        if host is not None:
            connection.putheader("Host", host)
        if token is not None:
            connection.putheader(TOKEN_HEADER, token)
        for name, value in (headers or {}).items():
            connection.putheader(name, value)
        if body is not None:
            connection.putheader("Content-Length", str(len(body)))
        connection.endheaders(body)
        response = connection.getresponse()
        return Answer(response.status, response.headers, response.read())
    finally:
        connection.close()


def post_json(server: Any, path: str, data: Any, **kwargs: Any) -> Answer:
    headers = {"Content-Type": "application/json", **kwargs.pop("headers", {})}
    return call(server, path, "POST", body=json.dumps(data).encode(), headers=headers, **kwargs)
