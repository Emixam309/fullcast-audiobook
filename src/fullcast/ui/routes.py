"""The page's first API routes: the overview and the event log."""

from __future__ import annotations

from typing import Any

from fullcast.ui import requests_api, views
from fullcast.ui.routing import ApiError, Request, route


@route("GET", "/api/overview")
def get_overview(request: Request) -> dict[str, Any]:
    waiting = {"answerable": requests_api.count_answerable(request.project)}
    return {**views.overview(request.project), "requests": waiting}


@route("GET", "/api/events")
def get_events(request: Request) -> dict[str, Any]:
    since = request.query.get("since")
    if since is None or since == "":
        return views.events(request.project)
    if not since.isascii() or not since.isdigit() or len(since) > 15:
        raise ApiError(400, "bad_since")
    return views.events(request.project, int(since))
