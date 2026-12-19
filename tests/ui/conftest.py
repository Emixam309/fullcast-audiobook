"""A page server on a free port of 127.0.0.1, started in a thread and stopped after the test."""

import pytest
from ui_client import TOKEN

from fullcast.ui.server import make_server


@pytest.fixture
def server(project):
    """The page's server on the shared test project (``read_up_to = vol02``)."""
    running = make_server(project, port=0, token=TOKEN).start()
    try:
        yield running
    finally:
        running.stop()
