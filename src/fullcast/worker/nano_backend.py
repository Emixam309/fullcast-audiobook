"""The engine image as the synthesis op sees it: nano-vllm-voxcpm, the check models, the
prepared references. Everything heavy is imported inside the methods."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

from fullcast.worker.lines import Judge


class NanoBackend:
    """See the module docstring. One per worker: the identity is checked once."""

    def __init__(self, models_dir: Path | None = None) -> None:
        from fullcast.worker.models import MODELS_DIR

        self.models_dir = models_dir or MODELS_DIR
        self._model_dir: str | None = None
        self._checked = False

    def _model(self) -> str:
        if self._model_dir is None:
            from fullcast.engine.nano import model_folder

            self._model_dir = model_folder(self.models_dir)
        return self._model_dir

    def check_identity(self) -> None:
        if not self._checked:
            from fullcast.engine.nano import apply_runtime_env, check_identity

            apply_runtime_env()
            check_identity()
            self._checked = True

    def prepare(self, source: Path, target: Path) -> None:
        from fullcast.engine.refs import prepare_reference

        prepare_reference(source, target)

    def encode(
        self, wavs: Sequence[Path], targets: Sequence[Path], cancelled: Callable[[], bool]
    ) -> None:
        from fullcast.engine.nano import encode_references

        encode_references(self._model(), wavs, targets, cancelled=cancelled)

    def start_engine(self, steps: int, max_sequences: int, loras: Sequence[Path]) -> Any:
        from fullcast.engine.nano import NanoEngine

        return NanoEngine(self._model(), steps, max_sequences, loras)

    def judge(self, worker: Any) -> Judge:
        from fullcast.worker.checks import shared_models
        from fullcast.worker.judging import TakeJudge

        over = worker.request_over
        return TakeJudge(lambda: shared_models(worker, over=over))

    def lora_problem(self, folder: Path) -> str | None:
        from fullcast.engine.nano import lora_problem

        return lora_problem(folder)

    def request(self, text: str, latents: bytes, reference_text: str | None,
                lora: str | None, seed: int, cfg: float) -> Any:  # fmt: skip
        from fullcast.engine.nano import SpeechRequest

        return SpeechRequest(text, latents, reference_text, lora, seed, cfg)

    def letters(self, text: str, language: str, *, spoken_numbers: bool = False) -> int:
        from fullcast.languages import get_language
        from fullcast.quality.take_check import letters_said

        return letters_said(text, get_language(language, spoken_numbers=spoken_numbers))
