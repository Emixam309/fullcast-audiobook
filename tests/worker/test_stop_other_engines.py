"""One model on the card at a time: what the start of a model stops."""

from fullcast.worker import media_emotion, media_separate, music_instruments
from fullcast.worker.checks import ENGINE_NAME as CHECKS
from fullcast.worker.synthesis import ENGINE_NAME as SYNTHESIS


class _Worker:
    def __init__(self):
        self.stopped = []

    def stop_engine(self, name):
        self.stopped.append(name)


def test_every_named_engine_but_the_kept_one_is_stopped():
    worker = _Worker()
    kept, other = media_separate.SEPARATOR_ENGINES
    media_separate.stop_other_engines(worker, kept)
    assert set(worker.stopped) == {other, CHECKS, SYNTHESIS, media_emotion.ENGINE_NAME,
                                   music_instruments.ENGINE_NAME}  # fmt: skip


def test_a_start_that_keeps_nothing_stops_the_emotion_model_too():
    worker = _Worker()
    media_separate.stop_other_engines(worker, "")
    assert media_emotion.ENGINE_NAME in worker.stopped
    assert media_emotion.ENGINE_NAME not in _stopped_keeping(media_emotion.ENGINE_NAME)


def _stopped_keeping(name):
    worker = _Worker()
    media_separate.stop_other_engines(worker, name)
    return worker.stopped
