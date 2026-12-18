"""The engine image as the synthesis op sees it: nano-vllm-voxcpm, the check models, the
prepared references. Everything heavy is imported inside the methods."""

from __future__ import annotations

from collections.abc import Sequence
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
        self._judge: Any = None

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

    def encode(self, wavs: Sequence[Path], targets: Sequence[Path]) -> None:
        from fullcast.engine.nano import encode_references

        encode_references(self._model(), wavs, targets)

    def start_engine(self, steps: int, max_sequences: int, loras: Sequence[Path]) -> Any:
        from fullcast.engine.nano import NanoEngine

        return NanoEngine(self._model(), steps, max_sequences, loras)

    def judge(self, worker: Any) -> Judge:
        from fullcast.worker.checks import shared_models
        from fullcast.worker.judging import TakeJudge

        if self._judge is None:
            # each call asks for the model engine: one that died is replaced
            self._judge = TakeJudge(lambda: shared_models(worker))
        return self._judge

    def lora_problem(self, folder: Path) -> str | None:
        from fullcast.engine.nano import lora_problem

        return lora_problem(folder)

    def request(self, text: str, latents: bytes, reference_text: str | None,
                lora: str | None, seed: int, cfg: float) -> Any:  # fmt: skip
        from fullcast.engine.nano import SpeechRequest

        return SpeechRequest(text, latents, reference_text, lora, seed, cfg)

    def letters(self, text: str, language: str) -> int:
        from fullcast.languages import get_language
        from fullcast.quality.take_check import letters

        return letters(text, get_language(language))
