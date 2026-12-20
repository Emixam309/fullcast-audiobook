"""The worker sessions of the music commands: the volume name of a session without one."""

from __future__ import annotations

from fullcast.music import sessions


def test_no_volume_is_the_name_the_casting_commands_use():
    from fullcast.casting.prepare import NO_VOLUME

    assert sessions.NO_VOLUME == NO_VOLUME == "vol00"


def test_the_default_factory_is_the_worker_session():
    from fullcast.session import WorkerSession

    assert sessions.default_session() is WorkerSession
