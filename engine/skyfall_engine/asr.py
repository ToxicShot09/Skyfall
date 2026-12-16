"""Speech to text on this computer, with the open Parakeet model.

It runs on MLX on a Mac, and on ONNX Runtime (on the processor) on Windows and Linux.

The host records one utterance while the talk key is held and sends it as
16 kHz mono 16-bit PCM. Nothing is streamed and no audio is written to disk.
"""

from __future__ import annotations

import re

from skyfall_engine import platforms

SAMPLE_RATE = 16_000
MAX_SECONDS = 60
MLX_MODEL = "mlx-community/parakeet-tdt-0.6b-v3"
ONNX_MODEL = "nemo-parakeet-tdt-0.6b-v3"
DEFAULT_MODEL = MLX_MODEL if platforms.CURRENT.name == "macos" else ONNX_MODEL

# Said on its own, any of these stops the running task instead of steering it.
_STOP_PHRASES = {
    "stop", "stop it", "stop that", "stop now", "please stop", "wait stop", "cancel", "cancel that",
    "abort", "never mind", "nevermind", "halt", "that's enough", "enough",
}


def is_stop(text: str) -> bool:
    words = re.sub(r"[^a-z' ]", "", text.lower()).split()
    return " ".join(words) in _STOP_PHRASES


class Transcriber:
    def __init__(self, model_id: str = DEFAULT_MODEL):
        self.model_id = model_id
        self._model = None

    def load(self) -> None:
        from parakeet_mlx import from_pretrained

        self._model = from_pretrained(self.model_id)

    def transcribe(self, pcm16: bytes) -> str:
        """Text of one utterance given as 16 kHz mono signed 16-bit little-endian PCM."""
        import mlx.core as mx
        from parakeet_mlx.audio import get_logmel

        samples = _samples(pcm16)
        if samples is None:
            return ""
        mel = get_logmel(mx.array(samples), self._model.preprocessor_config)
        return self._model.generate(mel)[0].text.strip()


class OnnxTranscriber:
    """The same model as 8-bit ONNX files (about 670 MB). Needs no graphics card."""

    def __init__(self, model_id: str = ONNX_MODEL):
        self.model_id = model_id
        self._model = None

    def load(self) -> None:
        import onnx_asr

        self._model = onnx_asr.load_model(self.model_id, quantization="int8", providers=["CPUExecutionProvider"])

    def transcribe(self, pcm16: bytes) -> str:
        samples = _samples(pcm16)
        return "" if samples is None else self._model.recognize(samples, sample_rate=SAMPLE_RATE).strip()


def make_transcriber(model_id: str):
    if platforms.CURRENT.name == "macos" and not model_id.startswith("nemo-"):
        return Transcriber(model_id)
    return OnnxTranscriber(model_id)


def _samples(pcm16: bytes):
    """PCM bytes as floats from -1 to 1, or None if it is too short to be speech."""
    import numpy as np

    samples = np.frombuffer(pcm16[: MAX_SECONDS * SAMPLE_RATE * 2], dtype="<i2").astype(np.float32) / 32768.0
    return samples if samples.size >= SAMPLE_RATE // 5 else None  # under 0.2 s: a key tap
