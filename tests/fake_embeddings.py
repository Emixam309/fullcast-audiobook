"""The fake worker's answer to ``embed`` (task B5b): the vector a test gives for the file's
name in ``FULLCAST_FAKE_EMBEDDINGS`` (a JSON object), else the fixed one."""

from __future__ import annotations

import json
import os
from pathlib import PurePosixPath

from fullcast.worker import protocol


def fake_embedding(item: str) -> protocol.Embedding:
    given = json.loads(os.environ.get("FULLCAST_FAKE_EMBEDDINGS", "{}"))
    return protocol.Embedding(tuple(given.get(PurePosixPath(item).name, (0.25, 0.5))))
