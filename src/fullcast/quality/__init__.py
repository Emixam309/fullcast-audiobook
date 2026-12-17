"""Checking takes: one transcription per take, read by every check.

Host-safe modules (standard library only, the host may import them): ``transcript``,
``verdict``, ``text_check``, ``report``. The others work on audio as numpy arrays and run in
the engine container, right after synthesis: ``signal``, ``tag_cut``, ``voice_drift``,
``take_check`` and ``judge``.
"""
