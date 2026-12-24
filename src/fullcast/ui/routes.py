"""The page's first API routes: the overview and the event log."""

from __future__ import annotations

from typing import Any

from fullcast.ui import guard_view, media_api, requests_api, views
from fullcast.ui.routing import ApiError, Request, route


@route("GET", "/api/overview")
def get_overview(request: Request) -> dict[str, Any]:
    project = request.project
    return {
        **views.overview(project),
        # what the left column says beside its entries, on every view
        "requests": requests_api.count_waiting(project),
        "guard": guard_view.guard_word(project),
        "media_voices": media_api.has_dubs(project),
    }


@route("GET", "/api/events")
def get_events(request: Request) -> dict[str, Any]:
    since = request.query.get("since")
    if since is None or since == "":
        return views.events(request.project)
    if not since.isascii() or not since.isdigit() or len(since) > 15:
        raise ApiError(400, "bad_since")
    return views.events(request.project, int(since))
